# Assistant Groq — rappels, résumé, voix, emails, organisation

Plateforme d'assistant personnel propulsée par **Groq** (LLM Llama 3.3, Whisper, TTS).
Backend FastAPI + SQLite, interface web servie par le backend, aucune étape de build.

## Fonctionnalités

| Module | Ce qu'il fait | Groq utilisé |
|---|---|---|
| **Assistant** | Chat + dictée vocale. Agent avec *tool calling* : crée/annule des rappels, gère les tâches, lit les emails triés, prépare des brouillons, génère le briefing | `llama-3.3-70b-versatile` + Whisper |
| **Rappels** | Création en langage naturel (« tous les lundis à 9h ») ou manuelle, récurrence jour/semaine/mois, notification navigateur + lecture vocale | `llama-3.1-8b-instant` (parsing) |
| **Résumé** | Texte (styles : court, points, détaillé, actions) ou audio/réunion (transcription → résumé). Map-reduce pour les longs documents | LLM + `whisper-large-v3-turbo` |
| **Text-to-speech** | Lecture de toute réponse/résumé/briefing | Groq TTS (anglais) ou voix du navigateur (français) |
| **Emails** | Synchronisation IMAP (lecture seule), tri automatique (catégorie, priorité, résumé, action requise), extraction de tâches, rédaction de réponses, envoi SMTP après validation | LLM (JSON mode) |
| **Organisation** | Brain dump → tâches priorisées, briefing quotidien lu à voix haute, liste de tâches | LLM |

## Démarrage

```powershell
cd assistant-groq
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # puis renseignez GROQ_API_KEY
uvicorn app.main:app --reload
```

Ouvrez http://localhost:8000 — documentation API interactive : http://localhost:8000/docs

### Emails (optionnel)
- **Gmail** : activez la 2FA, créez un *mot de passe d'application*, `IMAP_HOST=imap.gmail.com`, `SMTP_HOST=smtp.gmail.com`.
- **Outlook / Office 365** : `outlook.office365.com` / `smtp.office365.com` (les comptes avec auth moderne obligatoire nécessitent OAuth2 — voir « Évolutions »).
- `EMAIL_AUTO_SYNC_MINUTES=15` synchronise et trie automatiquement.

## Architecture

```
app/
├── main.py            # FastAPI, scheduler (APScheduler), gestion d'erreurs, fichiers statiques
├── config.py          # pydantic-settings (.env)
├── db.py, models.py   # SQLModel / SQLite — Reminder, Task, EmailMessage (dates en UTC)
├── llm.py             # SEUL point d'accès à Groq : chat, JSON, transcription, TTS (découpage + concat WAV)
├── services/
│   ├── reminders.py   # parsing NL, récurrences, déclenchement (rattrape les occurrences manquées)
│   ├── summarizer.py  # résumé simple ou map-reduce
│   ├── emails.py      # IMAP (BODY.PEEK, ne marque pas lu) / SMTP
│   ├── organizer.py   # tri des emails par lots, brain dump, briefing
│   └── assistant.py   # agent tool-calling (max 5 étapes)
├── routers/           # /api/reminders, /api/tasks, /api/emails, /api/summarize, /api/voice, /api/organize, /api/assistant
└── static/            # interface (HTML/CSS/JS vanilla)
tests/                 # pytest, Groq mocké
```

**Choix de conception**
- **Rappels** : le scheduler interroge la base toutes les `REMINDER_POLL_SECONDS` au lieu de stocker des jobs en mémoire → robuste aux redémarrages, occurrences récurrentes rattrapées. L'UI récupère les rappels déclenchés via `/api/reminders/notifications` puis les acquitte.
- **Sécurité emails** : l'agent ne peut **jamais** envoyer un email ; il produit un brouillon que l'utilisateur valide. IMAP en lecture seule.
- **Robustesse LLM** : sorties structurées en JSON mode, validation des catégories/priorités, ids hallucinés ignorés, erreurs d'outils renvoyées au modèle. Erreurs Groq → HTTP 502 (429 si quota).
- **Fuseau horaire** : tout est stocké en UTC ; une date sans fuseau reçue par l'API est interprétée dans `TIMEZONE`.
- **TTS** : les modèles TTS Groq ont une limite d'entrée courte, le texte est découpé par phrases puis les WAV sont recollés. Ils parlent anglais/arabe : pour le français, l'UI utilise la synthèse du navigateur par défaut (sélecteur « Voix »).

## Tests

```powershell
pip install -r requirements-dev.txt
pytest -q
```

## Évolutions possibles
- Authentification (OAuth Google/Microsoft) et multi-utilisateurs
- Gmail API / Microsoft Graph à la place d'IMAP, intégration calendrier
- Notifications push (Web Push, Telegram) quand le navigateur est fermé
- Postgres + Alembic, déploiement Docker
