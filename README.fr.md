# Contrôle des factures fournisseurs

**Chaque facture est comparée à ce qui a été commandé et à ce qui a été reçu, avant que quelqu'un la paie.**

[English version](README.md). Une démonstration de [Fastifo](https://fastifo.com) : l'entreprise Orvane, ses fournisseurs et leurs factures sont inventés.

![Une facture où deux chiffres sont entourés en rouge : plus que la quantité reçue, et un prix au-dessus de la commande](docs/fr.png)

## Ce que ça change

Sur les dix factures de cette démonstration, trois sont justes et partent directement au paiement. Les sept autres sont arrêtées, avec 4 872,52 € facturés en trop :

| Ce qui arrive | Ce que dit le programme |
|---|---|
| Un « rappel » qui est une facture déjà reçue | Déjà reçue : ne la payez pas |
| Un fournisseur connu qui donne un nouveau compte bancaire | Appelez-le avant de payer, au numéro que vous avez déjà. C'est ainsi que de faux fournisseurs se font payer |
| Un « registre du commerce » d'allure officielle, inconnu de tous | Fournisseur inconnu, sans commande |
| 120 m² de planches pour 100 reçus, et un prix au-dessus de la commande | 880,00 € de trop, les deux chiffres entourés en rouge |
| Des frais de dossier que personne n'a commandés | 35,00 € de trop |
| Une TVA mal calculée | 15,52 € de trop |
| Une facture juste, mais sans numéro de commande | Il propose la commande qui correspond ; vous confirmez |

Le message au fournisseur est déjà écrit. Ce qui est juste est payé avec un seul fichier pour la banque (virements SEPA), et rien ne peut être payé deux fois.

![La liste : les factures bloquées d'abord, puis les écarts à régler](docs/detail-fr.png)

## Les factures électroniques

Depuis le 1er septembre 2026, toute entreprise assujettie à la TVA en France doit pouvoir [recevoir des factures électroniques](https://entreprendre.service-public.gouv.fr/actualites/A18953?lang=fr). Elles contiennent des données, et pas seulement une page à regarder : il n'y a plus rien à recopier. Ce programme lit les [trois formats acceptés](https://www.impots.gouv.fr/factures-norme-afnor) : UBL, CII et Factur-X.

Un document scanné ne contient pas de données. Avec `python3 app.py --ai claude`, il est lu par une IA, et jamais payé avant qu'une personne l'ait regardé.

## L'essayer

Il faut Python 3.10 ou plus récent, et rien d'autre. Sous Windows, écrivez `python` au lieu de `python3`.

```bash
git clone https://github.com/fastifo-team/invoice-matching.git
cd invoice-matching
python3 app.py --lang fr
```

Ouvrez ensuite http://127.0.0.1:8000. Cliquez sur « Ajouter une facture » : deux exemples s'y téléchargent, l'un juste, l'autre avec un prix qui a augmenté. Ou donnez-lui une de vos factures électroniques : tout reste sur votre machine.

`python3 app.py import DOSSIER --lang fr` lit un dossier entier.

## Quand ça se passe mal

| Ce qui arrive | Ce que fait le programme |
|---|---|
| La même facture revient avec son numéro écrit autrement | Elle est reconnue |
| Deux personnes décident de la même facture en même temps | Une seule décision compte |
| Le compte bancaire change entre l'accord et le paiement | Le paiement est retenu |
| Un fournisseur se trompe en votre faveur | C'est affiché, et ne coûte rien |
| Un fichier est abîmé, ou fabriqué pour nuire | Il est refusé, et les autres passent |

## Dans votre entreprise

Nous le relierions aux commandes et aux réceptions de votre logiciel, à vos règles de validation, et à la plateforme ou à la boîte e-mail où arrivent vos factures.

Ce qui manque dans cette démonstration : la connexion, et des pages pour ajouter des fournisseurs ou des réceptions. Les avoirs et les autres monnaies sont laissés à une personne. Ce qu'elle n'a pas encore vécu : le fichier de paiement est à essayer avec le service de test de votre banque, et l'IA n'a été testée qu'avec un faux service. Les PDF d'exemple imitent Factur-X, sans être des fichiers PDF/A-3 certifiés.

## À l'intérieur

Du Python, avec sa seule bibliothèque standard, et la bibliothèque officielle d'Anthropic si vous voulez faire lire des documents scannés. Le code et ses commentaires sont en anglais.

| Fichier | Ce qu'il contient |
|---|---|
| [matching.py](matching.py) | Les contrôles, une fonction pour chacun |
| [einvoice.py](einvoice.py) | Lit UBL, CII et Factur-X, et en fait une seule sorte de facture |
| [claude_reader.py](claude_reader.py) | Lit les documents scannés avec l'IA |
| [ledger.py](ledger.py) | Les factures, commandes, réceptions et décisions, gardées dans SQLite |
| [payments.py](payments.py) | Le fichier pour la banque (pain.001) |
| [app.py](app.py), [pages.py](pages.py), [texts.py](texts.py) | Les pages, en français et en anglais |
| [demo.py](demo.py), [writers.py](writers.py) | L'entreprise inventée, et les factures de ses fournisseurs |
| [web.py](web.py), [i18n.py](i18n.py) | La petite base commune à nos démonstrations |

`python3 -m unittest` lance les 77 tests.

## Contact

Vos factures fournisseurs sont contrôlées à la main, ou pas du tout ? [Écrivez-nous](https://fastifo.com/contact).

© 2026 Fastifo. Vous pouvez lire et exécuter ce code pour juger de notre travail. Pour tout autre usage, [demandez-nous](LICENSE).
