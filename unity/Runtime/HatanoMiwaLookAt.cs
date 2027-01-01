using System.Collections.Generic;
using RootMotion.FinalIK;
using UnityEngine;

namespace HatanoMiwaVR
{
    /// <summary>
    /// Suivi de l'utilisateur par la tete et le buste du PNJ via FinalIK LookAtIK.
    /// Les yeux restent centres dans le visage tant que la tete peut suivre la cible ;
    /// si la cible depasse les limites de la tete, les yeux prennent uniquement le reste (borne).
    /// </summary>
    [ExecuteAlways]
    [DefaultExecutionOrder(10000)]
    [RequireComponent(typeof(Animator))]
    public class HatanoMiwaLookAt : MonoBehaviour
    {
        [Header("Ciblage")]
        [Tooltip("Active / desactive le suivi (retour en douceur a la pose de l'animation)")]
        public bool ciblageActif = true;

        [Tooltip("Cible a regarder. Vide + cibler le joueur par defaut = camera principale (le casque)")]
        public Transform cible;

        [Tooltip("Si la cible est vide au demarrage, prendre la camera principale")]
        public bool ciblerJoueurParDefaut = true;

        public Vector3 decalageCible = Vector3.zero;

        [Header("Zone de suivi")]
        [Tooltip("Au-dela de cette distance (m), le PNJ ne suit plus la cible")]
        public float distanceMax = 4f;

        [Tooltip("En dessous de cette distance (m), le PNJ regarde devant lui")]
        public float distanceMin = 0.15f;

        [Tooltip("Ouverture totale du cone devant le PNJ (degres) : 150 = 75 deg de chaque cote")]
        [Range(10f, 340f)] public float angleMax = 150f;

        [Header("Limites de la tete")]
        [Tooltip("Angle horizontal max de la tete a gauche / droite (degres)")]
        [Range(0f, 90f)] public float teteLacetMax = 60f;

        [Tooltip("Active le suivi vertical (lever / baisser la tete)")]
        public bool suivreVerticalement = true;

        [Tooltip("Angle vertical max de la tete vers le HAUT (degres)")]
        [Range(0f, 85f)] public float teteHautMax = 50f;

        [Tooltip("Angle vertical max de la tete vers le BAS (degres)")]
        [Range(0f, 80f)] public float teteBasMax = 35f;

        [Header("Poids et lissage")]
        [Range(0f, 1f)]
        [Tooltip("Poids de la tete dans LookAtIK (1 = la tete suit completement la cible, les yeux restent centres)")]
        public float partTete = 1.0f;

        [Range(0f, 1f)]
        [Tooltip("Part du buste (colonne) dans la rotation : 0.25 pour un mouvement souple du cou et du haut du dos")]
        public float partBuste = 0.25f;

        [Tooltip("Temps pour tourner la tete vers la nouvelle direction (s)")]
        public float lissage = 0.25f;

        [Tooltip("Temps pour entrer / sortir du suivi (s)")]
        public float fondu = 0.4f;

        [Header("Retour au repos")]
        [Tooltip("Temps de fondu pour revenir a la pose initiale quand la cible sort de la zone (s)")]
        [Range(0.1f, 3f)] public float fonduRetour = 1.15f;

        [Tooltip("Temps de lissage de la direction pendant le retour au repos (s)")]
        [Range(0.05f, 2.5f)] public float lissageRetour = 0.8f;

        [Header("Yeux (debordement uniquement)")]
        [Tooltip("Si coche, les yeux restent centres tant que la tete peut suivre, puis prennent uniquement l'excedent au-dela des limites de la tete.")]
        public bool suivreDesYeux = true;

        [Tooltip("Angle horizontal max des yeux quand la tete atteint sa limite (degres)")]
        [Range(0f, 25f)] public float oeilLacetMax = 15f;

        [Tooltip("Angle vertical max des yeux quand la tete atteint sa limite (degres)")]
        [Range(0f, 20f)] public float oeilTangageMax = 8f;

        [Tooltip("Correction fine optionnelle de l'oeil gauche (X = lacet, Y = tangage) en degres")]
        public Vector2 correctionOeilGauche = Vector2.zero;

        [Tooltip("Correction fine optionnelle de l'oeil droit (X = lacet, Y = tangage) en degres")]
        public Vector2 correctionOeilDroit = Vector2.zero;

        Animator anim;
        Transform tete;
        Transform oeilGauche, oeilDroit;
        LookAtIK ik;
        float poids, poidsVel, lacet, lacetVel, tangage, tangageVel;
        float resteLacet, resteLacetVel, resteTangage, resteTangageVel;
        bool init;
        bool yeuxInit;
        Quaternion oeilGaucheNeutre, oeilDroitNeutre;

        public float PoidsSuivi { get { return Mathf.Clamp01(poids); } }

        void Start()
        {
            anim = GetComponent<Animator>();
            if (anim == null || !anim.isHuman)
            {
                Debug.LogWarning("[HatanoMiwaLookAt] L'Animator doit etre Humanoid et avoir un Avatar valide.", this);
                enabled = false;
                return;
            }
            tete = anim.GetBoneTransform(HumanBodyBones.Head);
            if (tete == null)
            {
                Debug.LogWarning("[HatanoMiwaLookAt] Os Head introuvable sur l'Avatar Humanoid.", this);
                enabled = false;
                return;
            }
            if (Application.isPlaying && cible == null && ciblerJoueurParDefaut && Camera.main != null)
                cible = Camera.main.transform;
            PreparerIK();
            init = tete != null;
        }

        void PreparerIK()
        {
            var chaine = new List<Transform>();
            foreach (var b in new[] { HumanBodyBones.Spine, HumanBodyBones.Chest, HumanBodyBones.UpperChest, HumanBodyBones.Neck })
            {
                var t = anim.GetBoneTransform(b);
                if (t != null) chaine.Add(t);
            }

            oeilGauche = anim.GetBoneTransform(HumanBodyBones.LeftEye);
            oeilDroit = anim.GetBoneTransform(HumanBodyBones.RightEye);

            ik = GetComponent<LookAtIK>();
            if (ik == null) ik = gameObject.AddComponent<LookAtIK>();
            ik.enabled = false;
            ik.fixTransforms = false;

            // On ne donne PAS les yeux a LookAtIK : seule la chaine buste + tete est pilotee par FinalIK.
            if (!ik.solver.SetChain(chaine.ToArray(), tete, new Transform[0], transform))
            {
                Debug.LogWarning("[HatanoMiwaLookAt] Chaine LookAtIK invalide.", this);
                ik = null;
                return;
            }

            if (!yeuxInit)
            {
                yeuxInit = true;
                if (oeilGauche != null) oeilGaucheNeutre = oeilGauche.localRotation;
                if (oeilDroit != null) oeilDroitNeutre = oeilDroit.localRotation;
            }

            ik.solver.bodyWeight = partBuste;
            ik.solver.headWeight = partTete;
            ik.solver.eyesWeight = 0f;
            ik.solver.clampWeight = 0f;
            ik.solver.clampWeightHead = 0f;
            ik.solver.clampWeightEyes = 0f;
            ik.solver.IKPositionWeight = 0f;
        }

        Vector3 OrigineRegard()
        {
            // Ancre stable sur le pivot de la tete (+5 cm vers le haut) : evite le decalage
            // quand la tete/buste bouge a courte distance (eyeMid se deplace avec la rotation).
            if (tete != null)
                return tete.position + transform.up * 0.05f;
            return transform.position + transform.up * 1.5f;
        }

        bool DansLaZone(Vector3 origine, out Vector3 dir)
        {
            dir = Vector3.zero;
            if (!ciblageActif || cible == null) return false;
            Vector3 targetPos = cible.position + decalageCible;
            dir = targetPos - origine;
            float d = dir.magnitude;
            if (d > distanceMax || d < distanceMin) return false;
            Vector3 plat = Vector3.ProjectOnPlane(targetPos - transform.position, transform.up);
            if (plat.sqrMagnitude < 0.04f) return true;
            return Vector3.Angle(transform.forward, plat) <= angleMax * 0.5f;
        }

        void AppliquerOeil(Transform oeil, Quaternion neutre, float yawDeg, float pitchDeg)
        {
            if (oeil == null) return;
            // Reste centre sur la pose neutre du modele ; n'ajoute une rotation que si yaw/pitch != 0.
            if (Mathf.Abs(yawDeg) < 0.01f && Mathf.Abs(pitchDeg) < 0.01f)
            {
                oeil.localRotation = neutre;
                return;
            }
            // Rotation relative dans le repere de la tete (sans roulis).
            Quaternion parentRot = oeil.parent != null ? oeil.parent.rotation : transform.rotation;
            Quaternion baseWorld = parentRot * neutre;
            Vector3 upAxis = tete != null ? tete.forward : transform.up;
            Vector3 rightAxis = tete != null ? -tete.right : transform.right;
            // Fallback sur transform si l'axe de tete differe : on utilise le repere du corps autour de la pose neutre.
            Quaternion deltaWorld = Quaternion.AngleAxis(yawDeg, transform.up) * Quaternion.AngleAxis(pitchDeg, transform.right);
            oeil.rotation = deltaWorld * baseWorld;
        }

        bool AssurerSolver()
        {
            if (anim == null) anim = GetComponent<Animator>();
            if (anim == null || !anim.isHuman) return false;
            if (tete == null) tete = anim.GetBoneTransform(HumanBodyBones.Head);
            if (tete == null) return false;
            if (!yeuxInit || ik == null || ik.solver == null || ik.solver.head == null || ik.solver.head.transform == null)
                PreparerIK();
            init = tete != null && ik != null;
            return init;
        }

        void LateUpdate()
        {
            if (!Application.isPlaying) AssurerSolver();
            if (!init) return;
            if (Application.isPlaying && cible == null && ciblerJoueurParDefaut && Camera.main != null)
                cible = Camera.main.transform;

            Vector3 origine = OrigineRegard();
            Vector3 dir = Vector3.zero;
            bool actif = Application.isPlaying && DansLaZone(origine, out dir);

            float viseLacet = 0f, viseTangage = 0f;
            float excesLacet = 0f, excesTangage = 0f;
            if (actif)
            {
                Vector3 local = transform.InverseTransformDirection(dir);
                float rawLacet = Mathf.Atan2(local.x, local.z) * Mathf.Rad2Deg;
                float rawTangage = -Mathf.Atan2(local.y, new Vector2(local.x, local.z).magnitude) * Mathf.Rad2Deg;

                viseLacet = Mathf.Clamp(rawLacet, -teteLacetMax, teteLacetMax);
                viseTangage = suivreVerticalement ? Mathf.Clamp(rawTangage, -teteHautMax, teteBasMax) : 0f;

                // Les yeux ne bougent QUE pour l'excedent au-dela des limites de la tete.
                if (suivreDesYeux)
                {
                    excesLacet = Mathf.Clamp(rawLacet - viseLacet, -oeilLacetMax, oeilLacetMax);
                    excesTangage = suivreVerticalement ? Mathf.Clamp(rawTangage - viseTangage, -oeilTangageMax, oeilTangageMax) : 0f;
                }
            }

            float dureeFondu = actif ? fondu : fonduRetour;
            float dureeLissage = actif ? lissage : lissageRetour;
            poids = Mathf.SmoothDamp(poids, actif ? 1f : 0f, ref poidsVel, dureeFondu);
            lacet = Mathf.SmoothDampAngle(lacet, viseLacet, ref lacetVel, dureeLissage);
            tangage = Mathf.SmoothDampAngle(tangage, viseTangage, ref tangageVel, dureeLissage);
            resteLacet = Mathf.SmoothDampAngle(resteLacet, excesLacet, ref resteLacetVel, dureeLissage);
            resteTangage = Mathf.SmoothDampAngle(resteTangage, excesTangage, ref resteTangageVel, dureeLissage);

            if (ik == null) return;

            if (!Application.isPlaying)
            {
                ik.solver.IKPositionWeight = 0f;
                AppliquerOeil(oeilGauche, oeilGaucheNeutre, correctionOeilGauche.x, correctionOeilGauche.y);
                AppliquerOeil(oeilDroit, oeilDroitNeutre, correctionOeilDroit.x, correctionOeilDroit.y);
                return;
            }

            Vector3 vise = Quaternion.AngleAxis(lacet, transform.up) * Quaternion.AngleAxis(tangage, transform.right) * transform.forward;
            ik.solver.IKPosition = (tete != null ? tete.position : origine) + vise * 2f;
            ik.solver.IKPositionWeight = poids;
            ik.solver.bodyWeight = partBuste;
            ik.solver.headWeight = partTete;
            ik.solver.eyesWeight = 0f;
            if (poids > 0.0001f)
                ik.solver.Update();

            // Les yeux restent centres (exces = 0 tant que la tete suit la cible).
            AppliquerOeil(oeilGauche, oeilGaucheNeutre, resteLacet * poids + correctionOeilGauche.x, resteTangage * poids + correctionOeilGauche.y);
            AppliquerOeil(oeilDroit, oeilDroitNeutre, resteLacet * poids + correctionOeilDroit.x, resteTangage * poids + correctionOeilDroit.y);
        }

        void OnDrawGizmosSelected()
        {
            Vector3 o = transform.position + transform.up * 1.45f;
            Gizmos.color = new Color(0.2f, 0.8f, 1f, 0.8f);
            int n = 24; Vector3 prev = o;
            for (int i = 0; i <= n; i++)
            {
                float a = -angleMax * 0.5f + angleMax * i / n;
                Vector3 p = o + Quaternion.AngleAxis(a, transform.up) * transform.forward * distanceMax;
                Gizmos.DrawLine(prev, p); prev = p;
            }
            Gizmos.DrawLine(prev, o);
        }
    }
}
