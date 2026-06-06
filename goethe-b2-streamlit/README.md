# Goethe-Zertifikat B2 Trainer

Application Streamlit pour préparer le Goethe-Zertifikat B2 avec des tâches originales d'entraînement.

La structure suit le format B2 actuel :

- Lesen : 5 parties, 65 minutes
- Hören : 4 parties, environ 40 minutes
- Schreiben : 2 tâches, 75 minutes
- Sprechen : 2 parties, environ 15 minutes

Les tâches sont originales et conçues pour l'entraînement. Elles ne copient pas les sujets officiels Goethe et ne constituent pas une simulation officielle.

## Fonctionnalités

- Examen blanc complet
- Entraînement par module
- Banque locale : 200 items Lesen proches des 5 parties, 200 items Hören proches des 4 parties, sujets Schreiben et Sprechen enrichis
- Textes Lesen plus longs, variés et naturels, avec distracteurs plus subtils
- Scripts Hören de type interview, radio, conversation et exposé, avec synthèse vocale navigateur pour l'entraînement
- Correction QCM avec solution immédiate, puis explication détaillée uniquement via IA optionnelle
- Explication IA optionnelle des QCM : signification de la bonne réponse, règle de langue ou stratégie, tips en allemand et arabe classique
- Correction IA optionnelle de Schreiben avec feedback bilingue aligné sur Inhalt, Kohärenz, Wortschatz, Strukturen et Korrektheit
- Grilles Schreiben et Sprechen en allemand et arabe classique
- Sprechen : enregistrement micro local dans le navigateur, chronomètre, relecture audio et transcription navigateur optionnelle si disponible
- Feedback IA optionnel pour Sprechen à partir d'une transcription copiée/collée, sans envoi automatique de l'audio
- Tableau de bord par module
- Export PDF, CSV et JSON

## Installation locale

```bash
pip install -r requirements.txt
streamlit run app.py
```

## IA optionnelle

L'application fonctionne sans clé API. Aucun appel IA ne part automatiquement.

Pour activer l'IA, ajoutez dans les secrets Streamlit :

```toml
OPENAI_API_KEY = "sk-..."
OPENAI_MODEL = "gpt-4.1-mini"
```

Puis activez le bouton `KI aktivieren` dans la barre latérale. Les appels IA sont déclenchés uniquement par les boutons dédiés :

- `KI-Erklärung: Bedeutung, Regel und Tipps` dans la correction des QCM
- `Mit KI korrigieren` dans le module Schreiben
- `Mündliche Produktion mit KI auswerten` dans le module Sprechen, après collage d'une transcription

Le module Sprechen peut être utilisé sans IA : l'enregistrement audio reste local dans le navigateur. La transcription gratuite dépend de la Web Speech API du navigateur et peut être approximative.

## Déploiement Streamlit Cloud

Pour publier la version B2, configurez l'application Streamlit Cloud avec :

- Repository : `ayoublagroune-svg/goethe-streamlit`
- Branch : `main`
- Main file path : `goethe-b2-streamlit/app.py`
- Secrets : `OPENAI_API_KEY` seulement si vous voulez utiliser le Mode IA

Si une app existe déjà avec le fichier B1, changez seulement le champ `Main file path` vers `goethe-b2-streamlit/app.py`, puis relancez le déploiement.

## Sources de format

Le format est basé sur les informations publiques du Goethe-Institut :

- Module Lesen : 5 parties, 65 minutes
- Module Hören : environ 40 minutes
- Module Schreiben : 2 tâches, 75 minutes
- Module Sprechen : 2 parties, environ 15 minutes

Sources officielles :

- https://www.goethe.de/ins/de/de/prf/prf/gzb2/wi9.html
- https://bfu.goethe.de/b2_mod_2MX6/lesen.php
- https://bfu.goethe.de/b2_mod_2MX6/sprechen.php
