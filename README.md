# Invoice Collector

Petit outil Windows qui, à chaque ouverture de session, se connecte à tes espaces clients, télécharge les nouvelles factures et les range dans ton Cloud en suivant ta structure :

| Site | Rangé dans | Nom du fichier |
|---|---|---|
| Orange | `06 - Telecom et abonnements\[2025-02-02] Orange\Facture\AAAA` | `[AAAA-MM-JJ] Facture internet.pdf` / `Facture mobile.pdf` |
| TotalEnergies | `04 - Vie residentielle\[2024-12-17] Toulouse - 7 allee pierre de saint-roman\Energie\AAAA` | `[AAAA-MM-JJ] Facture electricite.pdf` |
| Promologis | `…\Loyer\AAAA` | `[AAAA-MM-01] Quittance du loyer.pdf` |
| Accenture (PeopleDoc) | `02 - Carriere et education\Carriere professionnelle\[2026-20XX] Accenture\Salaire\AAAA` | `[AAAA-MM-28] Bulletin de paie.pdf` |

Un PDF dont la date ou le type ne sont pas reconnus va dans `00 - A trier`. Rien n'est jamais écrasé ni supprimé.

## Installation

1. Télécharge `invoice-collector.exe` depuis la page **Releases** du dépôt.
2. Double-clique dessus. Il s'installe dans `%LOCALAPPDATA%\InvoiceCollector`, ajoute un raccourci dans le menu Démarrer et active le lancement au démarrage.
3. L'assistant ouvre ensuite chaque site dans une fenêtre du navigateur : connecte-toi (coche « rester connecté »), va sur la page qui liste tes factures, puis appuie sur Entrée dans la console. L'outil mémorise cette page.

Ensuite, tout est automatique : environ une minute après l'ouverture de session, la collecte tourne en arrière-plan (au plus une fois toutes les 20 h) et une notification indique combien de documents ont été rangés.

## Connexion aux sites

L'outil utilise **Microsoft Edge** avec un profil qui lui est propre. Les sessions restent ouvertes d'une fois sur l'autre, comme dans un navigateur normal.

Quand un site te déconnecte :
- si tu as enregistré tes identifiants (menu → 3, ou `invoice-collector.exe --set-credentials orange`), il remplit lui-même le formulaire. Les identifiants sont stockés dans le **Gestionnaire d'identification Windows**, jamais dans un fichier ;
- sinon, ou si le site demande un code SMS ou un captcha, une fenêtre s'ouvre et un message te demande de te connecter. La collecte reprend toute seule dès que c'est fait (10 minutes maximum).

## myPeopleDoc (bulletins Accenture) avec Camouwolf

myPeopleDoc est protégé par hCaptcha. Ce site passe donc par **Camouwolf**, le navigateur installé dans Janus (`engine: camouwolf` dans `config.yaml`), avec un profil et une empreinte d'appareil fixes pour que la session dure.

- Le script `scripts/peopledoc_camouwolf.py` tourne avec le Python de Janus (`camouwolf_python`). L'exécutable l'embarque et le lance tout seul.
- Il ne passe jamais le contrôle à ta place : quand la session expire, une fenêtre s'ouvre avec tes identifiants préremplis (s'ils sont enregistrés), tu cliques sur « Log in » et tu fais le contrôle s'il apparaît.
- Test manuel : `python.exe peopledoc_camouwolf.py --login` puis `python.exe peopledoc_camouwolf.py --run --out C:\temp\paie`.

## Commandes

```
invoice-collector.exe                      menu
invoice-collector.exe --run --force        collecte immédiate
invoice-collector.exe --run --site orange  un seul site
invoice-collector.exe --run --full         tout l'historique disponible
invoice-collector.exe --setup              reconnecter / réapprendre les pages
invoice-collector.exe --uninstall          retirer le lancement au démarrage
```

Journal : `%LOCALAPPDATA%\InvoiceCollector\logs\invoice-collector.log`

## Réglages

`%LOCALAPPDATA%\InvoiceCollector\config.yaml` (menu → 4) :
- `cloud_root` : racine du Cloud (`C:\LACIE\Cloud\RICHARD Jason`) ;
- pour chaque site : la page d'entrée, les mots qui repèrent un lien de téléchargement (`link_patterns`), les motifs de date et les règles de rangement (`rules`) ;
- si un site n'expose pas de lien détectable, ajoute `download_selector: 'sélecteur CSS'` pour ce site.

Pour ajouter un site, copie un bloc existant sous `sites:` et adapte-le, puis lance `--setup --site <nom>`.

## Fonctionnement

1. Ouvre la page des factures mémorisée et vérifie la connexion.
2. Repère les liens et boutons de téléchargement (texte, `href` en `.pdf`, attribut `download`), y compris dans les iframes.
3. Récupère le PDF, quelle que soit la façon dont le site le livre : lien direct, téléchargement, ouverture dans un onglet.
4. Ignore les documents déjà connus (empreinte SHA-256 comparée aux fichiers déjà présents dans les dossiers de destination). La collecte s'arrête après 3 documents connus d'affilée.
5. Lit le texte du PDF pour trouver la date et le type, puis le range.

## Développement

```
pip install -r requirements.txt pytest reportlab
python -m pytest -q          # tests (dont un faux espace client local piloté par Chrome/Edge)
python run.py --run --force --headed
```

Chaque push lance les tests sous Windows et Linux, puis construit l'exécutable. Chaque push sur `main` publie (ou met à jour) la version indiquée dans `src/invoice_collector/__init__.py`, avec le `.exe` en téléchargement.
