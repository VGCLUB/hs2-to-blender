using System;
using System.Collections.Generic;
using UnityEngine;

namespace HS2Importer
{
    /// <summary>
    /// Lecteur de test de repliques vocales (ex. dialogue FR de "And After, the game")
    /// pour valider uLipSync + HS2LipSyncController en mode Play.
    /// </summary>
    public class HS2DialogueTestPlayer : MonoBehaviour
    {
        [Serializable]
        public class DialogueLine
        {
            public string id;
            public string speaker;
            [TextArea(2, 4)] public string text;
            public AudioClip clip;
        }

        public AudioSource audioSource;
        public List<DialogueLine> lines = new List<DialogueLine>();
        public bool autoPlayOnStart = true;
        public float delayBetweenLines = 0.8f;
        public bool loopSequence = false;

        int _currentIndex = -1;
        float _waitTimer;

        void Start()
        {
            if (audioSource == null) audioSource = GetComponent<AudioSource>();
            if (autoPlayOnStart && lines.Count > 0)
            {
                _waitTimer = 0.5f;
            }
        }

        void Update()
        {
            if (lines.Count == 0 || audioSource == null) return;

            if (audioSource.isPlaying) return;

            if (_waitTimer > 0f)
            {
                _waitTimer -= Time.deltaTime;
                if (_waitTimer <= 0f)
                {
                    PlayNext();
                }
            }
        }

        [ContextMenu("Jouer la réplique suivante")]
        public void PlayNext()
        {
            if (lines.Count == 0 || audioSource == null) return;
            _currentIndex++;
            if (_currentIndex >= lines.Count)
            {
                if (!loopSequence) return;
                _currentIndex = 0;
            }
            PlayIndex(_currentIndex);
        }

        [ContextMenu("Rejouer depuis le début")]
        public void Restart()
        {
            _currentIndex = -1;
            _waitTimer = 0.05f;
        }

        public void PlayIndex(int idx)
        {
            if (idx < 0 || idx >= lines.Count || audioSource == null) return;
            var line = lines[idx];
            Debug.Log($"[Dialogue {line.id}] {line.speaker} : \"{line.text}\"");
            if (line.clip != null)
            {
                audioSource.clip = line.clip;
                audioSource.Play();
                _waitTimer = delayBetweenLines;
            }
        }
    }
}
