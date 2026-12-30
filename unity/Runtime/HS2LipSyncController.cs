using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;

namespace HS2Importer
{
    /// <summary>
    /// Pilote les BlendShapes faciaux d'un personnage HS2 (bouche A/I/U/E/O + dents + langue + clignement)
    /// a partir de uLipSync (hecomi/uLipSync, licence MIT) s'il est present, avec repli FFT autonome sur AudioSource.
    /// Aucune dependance de compilation dure sur uLipSync : fonctionne meme avant installation du package UPM.
    /// </summary>
    [DisallowMultipleComponent]
    public class HS2LipSyncController : MonoBehaviour
    {
        [Header("Renderers HS2 (auto-detectes si vides)")]
        public SkinnedMeshRenderer headRenderer;
        public SkinnedMeshRenderer toothRenderer;
        public SkinnedMeshRenderer tongueRenderer;
        public SkinnedMeshRenderer eyelashesRenderer;

        [Header("Audio / uLipSync")]
        public AudioSource audioSource;
        [Tooltip("Composant uLipSync (hecomi/uLipSync) auto-detecte sur cet objet ou ses enfants.")]
        public Component uLipSyncComponent;

        [Header("Reglages Lip-Sync")]
        [Range(0f, 100f)] public float maxWeight = 78f;
        [Range(0.01f, 0.3f)] public float smoothTime = 0.055f;
        [Range(0.0001f, 0.05f)] public float volumeThreshold = 0.004f;
        [Range(0.5f, 8f)] public float volumeGain = 2.6f;

        [Header("Clignement naturel des yeux")]
        public bool enableAutoBlink = true;
        public float minBlinkInterval = 2.4f;
        public float maxBlinkInterval = 5.8f;
        public float blinkDuration = 0.14f;

        [Header("Optimisation VR (classes multi-PNJ)")]
        [Tooltip("Coupe le lip-sync et le clignement si le PNJ est au-dela de cette distance de la camera (sauf si AudioSource joue).")]
        [Range(0f, 30f)] public float maxActiveDistance = 6.0f;

        // Indices des BlendShapes caches
        int _idxA = -1, _idxI = -1, _idxU = -1, _idxE = -1, _idxO = -1;
        int _idxToothOpen0 = -1, _idxToothOpen1 = -1;
        int _idxTongueOpen1 = -1;
        int _idxHeadBlink = -1, _idxLashBlink = -1;

        // Poids lisses (0..1)
        float _wA, _wI, _wU, _wE, _wO;
        float _vA, _vI, _vU, _vE, _vO;
        float _tA, _tI, _tU, _tE, _tO;
        bool _manualOverride;

        // Reflection cache pour uLipSync (com.hecomi.ulipsync)
        PropertyInfo _propResult;
        FieldInfo _fieldResult;
        FieldInfo _fieldVolume;
        FieldInfo _fieldPhoneme;
        FieldInfo _fieldPhonemeRatios;
        FieldInfo _fieldProfile;
        bool _reflectionChecked;

        // Repli FFT autonome si uLipSync absent ou sans profil
        readonly float[] _spectrum = new float[256];
        readonly float[] _samples = new float[256];

        // Clignement
        float _nextBlinkTime;
        float _blinkTimer = -1f;

        void Awake()
        {
            AutoBind();
            ScheduleNextBlink();
        }

        void OnEnable()
        {
            if (headRenderer == null) AutoBind();
            ScheduleNextBlink();
        }

        public void AutoBind()
        {
            if (audioSource == null) audioSource = GetComponent<AudioSource>() ?? GetComponentInChildren<AudioSource>(true);

            foreach (var smr in GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                string n = smr.gameObject.name;
                if (headRenderer == null && n == "o_head") headRenderer = smr;
                else if (toothRenderer == null && n == "o_tooth") toothRenderer = smr;
                else if (tongueRenderer == null && n == "o_tang") tongueRenderer = smr;
                else if (eyelashesRenderer == null && n == "o_eyelashes") eyelashesRenderer = smr;
            }

            if (uLipSyncComponent == null)
            {
                foreach (var c in GetComponentsInChildren<Component>(true))
                {
                    if (c != null && c.GetType().FullName == "uLipSync.uLipSync")
                    {
                        uLipSyncComponent = c;
                        break;
                    }
                }
            }

            CacheBlendShapeIndices();
            CacheULipSyncReflection();
        }

        static int FindBlendShape(SkinnedMeshRenderer smr, params string[] suffixes)
        {
            if (smr == null || smr.sharedMesh == null) return -1;
            var mesh = smr.sharedMesh;
            int count = mesh.blendShapeCount;
            for (int s = 0; s < suffixes.Length; s++)
            {
                string suf = suffixes[s];
                for (int i = 0; i < count; i++)
                {
                    string name = mesh.GetBlendShapeName(i);
                    if (name.EndsWith(suf, StringComparison.OrdinalIgnoreCase) ||
                        name.IndexOf(suf, StringComparison.OrdinalIgnoreCase) >= 0)
                        return i;
                }
            }
            return -1;
        }

        void CacheBlendShapeIndices()
        {
            _idxA = FindBlendShape(headRenderer, "k18_a", "k09_open1");
            _idxI = FindBlendShape(headRenderer, "k19_i");
            _idxU = FindBlendShape(headRenderer, "k20_u");
            _idxE = FindBlendShape(headRenderer, "k21_e");
            _idxO = FindBlendShape(headRenderer, "k22_o");
            _idxHeadBlink = FindBlendShape(headRenderer, "e01_close");

            _idxToothOpen0 = FindBlendShape(toothRenderer, "k01_open0");
            _idxToothOpen1 = FindBlendShape(toothRenderer, "k02_open1", "k01_open0");
            _idxTongueOpen1 = FindBlendShape(tongueRenderer, "k02_open1", "k01_open0");
            _idxLashBlink = FindBlendShape(eyelashesRenderer, "e01_close");
        }

        void CacheULipSyncReflection()
        {
            _reflectionChecked = true;
            if (uLipSyncComponent == null) return;
            var t = uLipSyncComponent.GetType();
            const BindingFlags bf = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            _propResult = t.GetProperty("result", bf);
            _fieldResult = t.GetField("result", bf);
            _fieldProfile = t.GetField("profile", bf);

            Type infoType = _propResult != null ? _propResult.PropertyType : (_fieldResult != null ? _fieldResult.FieldType : null);
            if (infoType != null)
            {
                _fieldVolume = infoType.GetField("volume", bf);
                _fieldPhoneme = infoType.GetField("phoneme", bf);
                _fieldPhonemeRatios = infoType.GetField("phonemeRatios", bf);
            }
        }

        /// <summary>Pilote manuellement les 5 voyelles (0..1) depuis un script externe ou un test.</summary>
        public void SetVisemes(float a, float i, float u, float e, float o)
        {
            _manualOverride = true;
            _tA = Mathf.Clamp01(a);
            _tI = Mathf.Clamp01(i);
            _tU = Mathf.Clamp01(u);
            _tE = Mathf.Clamp01(e);
            _tO = Mathf.Clamp01(o);
        }

        public void ClearManualOverride()
        {
            _manualOverride = false;
        }

        bool TrySampleULipSync()
        {
            if (uLipSyncComponent == null) return false;
            if (!_reflectionChecked) CacheULipSyncReflection();
            if (_propResult == null && _fieldResult == null) return false;

            // Si aucun profil MFCC n'est assigne a uLipSync, basculer proprement sur le repli FFT.
            if (_fieldProfile != null && _fieldProfile.GetValue(uLipSyncComponent) == null)
                return false;

            object info = _propResult != null
                ? _propResult.GetValue(uLipSyncComponent)
                : _fieldResult.GetValue(uLipSyncComponent);
            if (info == null) return false;

            float vol = _fieldVolume != null ? Convert.ToSingle(_fieldVolume.GetValue(info)) : 0f;
            float amp = Mathf.Clamp01((vol - volumeThreshold) * volumeGain * 4f);
            if (amp <= 0.001f)
            {
                _tA = _tI = _tU = _tE = _tO = 0f;
                return true;
            }

            _tA = _tI = _tU = _tE = _tO = 0f;
            var ratios = _fieldPhonemeRatios != null ? _fieldPhonemeRatios.GetValue(info) as Dictionary<string, float> : null;
            if (ratios != null && ratios.Count > 0)
            {
                foreach (var kv in ratios)
                {
                    string k = (kv.Key ?? "").Trim().ToUpperInvariant();
                    float v = Mathf.Clamp01(kv.Value) * amp;
                    if (k == "A" || k == "AA") _tA = Mathf.Max(_tA, v);
                    else if (k == "I" || k == "IH") _tI = Mathf.Max(_tI, v);
                    else if (k == "U" || k == "OU") _tU = Mathf.Max(_tU, v);
                    else if (k == "E" || k == "EE") _tE = Mathf.Max(_tE, v);
                    else if (k == "O" || k == "OH") _tO = Mathf.Max(_tO, v);
                }
            }
            else if (_fieldPhoneme != null)
            {
                string ph = ((_fieldPhoneme.GetValue(info) as string) ?? "").Trim().ToUpperInvariant();
                if (ph == "A" || ph == "AA") _tA = amp;
                else if (ph == "I" || ph == "IH") _tI = amp;
                else if (ph == "U" || ph == "OU") _tU = amp;
                else if (ph == "E" || ph == "EE") _tE = amp;
                else if (ph == "O" || ph == "OH") _tO = amp;
            }
            return true;
        }

        void SampleAudioFallback()
        {
            if (audioSource == null || !audioSource.isPlaying)
            {
                _tA = _tI = _tU = _tE = _tO = 0f;
                return;
            }

            audioSource.GetOutputData(_samples, 0);
            float sumSq = 0f;
            for (int i = 0; i < _samples.Length; i++) sumSq += _samples[i] * _samples[i];
            float rms = Mathf.Sqrt(sumSq / _samples.Length);
            float amp = Mathf.Clamp01((rms - volumeThreshold) * volumeGain * 4.5f);
            if (amp <= 0.01f)
            {
                _tA = _tI = _tU = _tE = _tO = 0f;
                return;
            }

            audioSource.GetSpectrumData(_spectrum, 0, FFTWindow.BlackmanHarris);
            float low = BandEnergy(2, 10);    // ~200-900 Hz (O/U)
            float mid = BandEnergy(10, 28);   // ~900-2400 Hz (A/E)
            float high = BandEnergy(28, 70);  // ~2400-6000 Hz (I/E)
            float tot = low + mid + high + 1e-6f;
            float rL = low / tot, rM = mid / tot, rH = high / tot;

            _tA = amp * Mathf.Clamp01(rM * 1.4f + rL * 0.3f);
            _tO = amp * Mathf.Clamp01(rL * 1.2f);
            _tU = amp * Mathf.Clamp01(rL * 0.8f * (1f - rH));
            _tE = amp * Mathf.Clamp01((rM * 0.7f + rH * 0.7f));
            _tI = amp * Mathf.Clamp01(rH * 1.3f);
        }

        float BandEnergy(int from, int to)
        {
            float e = 0f;
            int end = Mathf.Min(to, _spectrum.Length);
            for (int i = from; i < end; i++) e += _spectrum[i];
            return e;
        }

        void LateUpdate()
        {
            // Culling distance VR : si le PNJ est loin et silencieux, ne pas calculer le lip-sync/clignement
            if (maxActiveDistance > 0.1f && !_manualOverride && (audioSource == null || !audioSource.isPlaying))
            {
                var cam = Camera.main;
                if (cam != null)
                {
                    float sqrDist = (cam.transform.position - transform.position).sqrMagnitude;
                    if (sqrDist > maxActiveDistance * maxActiveDistance)
                        return;
                }
            }

            if (!_manualOverride)
            {
                if (!TrySampleULipSync())
                    SampleAudioFallback();
            }

            float dt = Time.deltaTime;
            _wA = Mathf.SmoothDamp(_wA, _tA, ref _vA, smoothTime, Mathf.Infinity, dt);
            _wI = Mathf.SmoothDamp(_wI, _tI, ref _vI, smoothTime, Mathf.Infinity, dt);
            _wU = Mathf.SmoothDamp(_wU, _tU, ref _vU, smoothTime, Mathf.Infinity, dt);
            _wE = Mathf.SmoothDamp(_wE, _tE, ref _vE, smoothTime, Mathf.Infinity, dt);
            _wO = Mathf.SmoothDamp(_wO, _tO, ref _vO, smoothTime, Mathf.Infinity, dt);

            // Clamping global pour eviter d'additionner plusieurs voyelles au-dela d'une ouverture naturelle
            float sum = _wA + _wI + _wU + _wE + _wO;
            float scale = sum > 1.0f ? (1.0f / sum) : 1.0f;
            float a = _wA * scale * maxWeight;
            float i = _wI * scale * maxWeight;
            float u = _wU * scale * maxWeight;
            float e = _wE * scale * maxWeight;
            float o = _wO * scale * maxWeight;

            SetWeight(headRenderer, _idxA, a);
            SetWeight(headRenderer, _idxI, i);
            SetWeight(headRenderer, _idxU, u);
            SetWeight(headRenderer, _idxE, e);
            SetWeight(headRenderer, _idxO, o);

            // Synchro dents & langue (comme vmd_dance.py)
            float toothOpen1 = Mathf.Clamp(a * 0.45f + e * 0.30f, 0f, maxWeight);
            float toothOpen0 = Mathf.Clamp(o * 0.45f, 0f, maxWeight);
            float tongueOpen1 = Mathf.Clamp(a * 0.30f, 0f, maxWeight);
            SetWeight(toothRenderer, _idxToothOpen1, toothOpen1);
            SetWeight(toothRenderer, _idxToothOpen0, toothOpen0);
            SetWeight(tongueRenderer, _idxTongueOpen1, tongueOpen1);

            if (enableAutoBlink) UpdateBlink(dt);
        }

        void UpdateBlink(float dt)
        {
            if (_idxHeadBlink < 0) return;
            if (_blinkTimer < 0f)
            {
                if (Time.time >= _nextBlinkTime) _blinkTimer = 0f;
                return;
            }
            _blinkTimer += dt;
            float half = Mathf.Max(0.02f, blinkDuration * 0.5f);
            float w;
            if (_blinkTimer < half)
                w = (_blinkTimer / half) * 100f;
            else if (_blinkTimer < blinkDuration)
                w = (1f - (_blinkTimer - half) / half) * 100f;
            else
            {
                w = 0f;
                _blinkTimer = -1f;
                ScheduleNextBlink();
            }
            SetWeight(headRenderer, _idxHeadBlink, w);
            SetWeight(eyelashesRenderer, _idxLashBlink, w);
        }

        void ScheduleNextBlink()
        {
            _nextBlinkTime = Time.time + UnityEngine.Random.Range(minBlinkInterval, maxBlinkInterval);
        }

        static void SetWeight(SkinnedMeshRenderer smr, int idx, float weight)
        {
            if (smr != null && idx >= 0 && smr.sharedMesh != null && idx < smr.sharedMesh.blendShapeCount)
                smr.SetBlendShapeWeight(idx, weight);
        }
    }
}
