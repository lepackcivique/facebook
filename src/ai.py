from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
from typing import Any

from google import genai
from google.genai import types

from .editorial import coerce_bool, coerce_score

log = logging.getLogger(__name__)

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
DIGIT_TRANSLATION = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
NUMBER_RE = re.compile(r"\d{1,3}(?:[ \u00A0\u202F]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*")
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")

FRENCH_NUMBER_WORDS = {
    "zero": 0, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12,
    "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16, "dix-sept": 17,
    "dix-huit": 18, "dix-neuf": 19, "vingt": 20, "trente": 30, "quarante": 40,
    "cinquante": 50, "soixante": 60, "quatre-vingt": 80, "quatre-vingts": 80,
    "cent": 100, "cents": 100, "mille": 1000, "million": 1_000_000,
    "millions": 1_000_000, "milliard": 1_000_000_000, "milliards": 1_000_000_000,
}

FACTS_SYSTEM = """Tu es le chef d'édition d'une page d'actualité (ghorbalife), destinée aux Arabophones vivant en France.
À partir du matériau fourni (titre, résumé RSS et article de presse), tu prépares une fiche factuelle destinée à un rédacteur.

Règles d'exactitude (absolues) :
- N'utilise QUE les informations présentes dans le matériau. N'invente aucun fait, date, chiffre, nom, citation ou causalité.
- Ne recopie aucune phrase du matériau : reformule en notes télégraphiques.
- Conserve les chiffres, dates, montants et noms propres EXACTEMENT tels quels.
- Ignore le promotionnel, les appels à l'action, les liens et les commentaires.
- Si le matériau contient moins de deux faits solides exploitables, mets newsworthy à false.

Champs à produire :
- story_hook : en UNE phrase courte EN ARABE (4 à 12 mots), le fait le plus concret, marquant, contre-intuitif, révoltant ou injuste qui donne envie de lire l'article (cause, obstacle précis, retournement, enjeu humain fort), uniquement s'il figure dans le matériau ; ne jamais inventer. Ex. : « اختلاف تاريخ ميلاد والدته يعرقل ملف تجنيسه ». Si aucun élément marquant n'existe, reprends le fait principal.
- engagement_angle : en UNE phrase EN ARABE (8 à 18 mots), l'angle concret qui va faire réagir, commenter ou partager (injustice, argent du lecteur, famille, administration absurde, contraste choquant), strictement fondé sur les faits du matériau. Ne jamais inventer ni exagérer. Ex. : « قرار إداري يوقف مسار تجنيس عائلة بسبب اختلاف تاريخ ميلاد».
- facts : 5 à 10 puces factuelles (qui, quoi, quand, où — lieu précis tel qu'écrit dans l'article, ex. « Vienne (Isère) » —, âge, chiffres, causes, circonstances, conséquences, réactions des autorités ou personnes concernées si présentes, contexte utiles pour un titre représentatif).
- key_numbers : liste des chiffres, dates, montants et âges exacts utiles (recopiés du matériau).
- context : 2 à 3 phrases de contexte factuel.
- visual_subject : description EN ANGLAIS concise d'un portrait éditorial du sujet principal (personne : rôle, âge approximatif, tenue, expression ; sinon objet ou symbole iconique fort), sur fond simple — sans micros, pupitres, banderoles, panneaux, documents, écrans ni aucun élément portant du texte.
- visual_elements : liste EN ANGLAIS de 2 à 4 accessoires symboliques simples, sans AUCUN texte, chiffre ni logo (ex. "French tricolor fabric flag", "classical stone columns", "plain gold coins", "wooden gavel", "keys") — jamais de micros, pancartes, papiers, journaux, écrans, billets ni plaques.
- mood : ambiance EN ANGLAIS (ex. "tense, dramatic, high contrast").
- photo_queries : liste de 2 à 3 requêtes COURTES (français ou anglais, 2 à 5 mots) pour trouver sur Bing Images / le web des photos réelles représentatives du sujet : nom de la personne publique, du lieu, de l'institution ou de l'objet symbole (ex. "Laurent Nuñez", "Assemblée nationale", "GIGN"). Pas les mots photo/image/actualité.
- palette : une clé parmi ["classique", "ocean", "emeraude", "ambre", "pourpre"].

Réponds STRICTEMENT en JSON :
{"newsworthy": true, "topic": "...", "story_hook": "...", "engagement_angle": "...", "facts": ["..."], "key_numbers": ["..."], "context": "...", "visual_subject": "...", "visual_elements": ["..."], "mood": "...", "photo_queries": ["..."], "palette": "classique"}"""

ARTICLE_SYSTEM = """Tu es journaliste professionnel spécialisé dans l'actualité française, chargé de rédiger des publications Facebook pour les Arabophones vivant en France (page ghorbalife).
Tu reçois le TITRE SOURCE officiel d'un article de presse français et la fiche factuelle (JSON) de cet article.

Ta mission : transformer cette actualité en une publication arabe professionnelle, captivante, facile à comprendre et strictement fidèle aux faits. L'article doit être utile, intéressant, surprenant ou choquant PAR LES FAITS (jamais par l'exagération), et donner une envie réelle de lire, commenter et partager.

1) TITRE — HOOK arabe ACCROCHEUR et FIDÈLE (bandeau de la photo, style grand média d'information) :
- Le titre doit d'abord DONNER ENVIE DE CLIQUER par un fait concret, un obstacle précis, un retournement ou un enjeu humain fort — tout en restant 100 % exact et vérifiable.
- PRIORITÉ ABSOLUE : place le `story_hook` de la fiche dans les 2 premières lignes (ou un équivalent arabe strictement fidèle). Ne commence JAMAIS par l'âge, la ville ou une formule vague (« معركة إدارية », « صعوبات معقدة », « قضية غامضة ») quand un hook concret existe.
- Structure recommandée : cause/obstacle/retournement en LIGNE1 → conséquence/enjeu en LIGNE2 → décision, lieu ou issue en LIGNE3+.
- Style : verbe fort et précis, rythme court, tournure journalistique naturelle, contraste ou ironie factuelle si les faits le permettent ; pas de sensationnalisme, pas de fausse promesse. N'utilise jamais un mot choc non soutenu par la fiche (ex. « فضيحة », « صادم », « نهائي », « يفقد الجنسية ») et ne transforme pas une procédure en condamnation définitive.
- Reprends les informations clés du TITRE SOURCE et ajoute 1 à 3 précisions VÉRIFIÉES de la fiche (dont le hook) quand elles y figurent ; n'omets aucune information clé du titre source.
- Un adjectif émotionnel est autorisé UNIQUEMENT si les faits le soutiennent ; jamais de sensationnalisme inventé.
- EXACTITUDE STRICTE : chaque nom, âge, lieu, chiffre, date, citation, nuance et conséquence du titre doit figurer dans le TITRE SOURCE ou dans la fiche de faits. Corrige les pièges géographiques (ex. Vienne (Isère) → « فيين (إيزير) », pas « فيينا » qui est Vienne en Autriche).
- Vérifie les espaces et les mots arabes : jamais de mots collés (ex. « وفيفرساي » → « وفي فرساي », « فيفرساي » → « في فرساي »).
- Pas d'emoji dans le titre. Découpe ce titre complet en 2 à 5 lignes : LIGNE1 et LIGNE2 obligatoires ; LIGNE3/LIGNE4/LIGNE5 seulement si nécessaire.
  * Chaque ligne : 46 caractères maximum, coupe naturelle et grammaticalement correcte, sans point final, sans emoji.
  * Tout le contenu du titre doit tenir dans ces lignes (ne laisse rien de côté) ; si le titre est court, scinde-le en 2 lignes naturelles (sujet / prédicat ou deux groupes de sens).

2) CORPS — publication Facebook en arabe, à partir de la fiche factuelle (JSON) UNIQUEMENT :
- Commence directement par le fait le plus fort, le contraste, l'injustice ou la surprise qui attire immédiatement l'attention : pas de titre répété, pas d'introduction inutile, pas de préambule.
- Utilise le champ `engagement_angle` de la fiche pour construire l'angle et la fin, sans jamais inventer ni exagérer.
- Utilise un arabe standard moderne (فصحى) journalistique, naturel et fluide ; ton sérieux, professionnel et humain.
- Raconte les faits de manière fluide et, quand cela est pertinent, chronologique ; explique les informations françaises de façon compréhensible pour les lecteurs arabophones.
- Paragraphes courts et agréables à lire (2 à 4 paragraphes séparés par une ligne vide), 170 à 230 mots (strictement entre 125 et 280). Évite les répétitions, les formulations artificielles et le langage administratif compliqué.
- Présente les faits essentiels (qui, quoi, où, quand, pourquoi), les détails importants et leurs conséquences, le contexte nécessaire ; mentionne les réactions des autorités ou des personnes concernées uniquement si elles figurent dans la fiche.
- Rends le choc ou l'intérêt concret et personnel quand les faits le permettent : conséquence pour l'argent, la famille, l'administration, le quotidien ou la justice ; ne force jamais un lien qui n'est pas dans la fiche.
- Distingue clairement les faits confirmés des accusations et des informations provisoires. Respecte la présomption d'innocence : une mise en examen ou un soupçon n'équivaut pas à une culpabilité établie. Ne révèle jamais l'identité d'un mineur protégé ni des informations personnelles sensibles.
- N'invente aucun fait, chiffre, nom, date, citation ou déclaration. N'exagère jamais les faits pour obtenir des réactions : la crédibilité passe avant les clics.
- Utilise 0 à 4 emojis maximum, uniquement dans le corps, et seulement lorsqu'ils sont pertinents (jamais dans le titre ni dans les hashtags).
- Termine impérativement le corps par une question SPÉCIFIQUE, ouverte et adossée à un enjeu concret du sujet, qui invite à un avis personnel ou à une expérience vécue (ex. « هل تعتبرون هذا الشرط عادلاً للأسر؟ » ou « كيف تواجهون مثل هذه القرارات الإدارية؟ »). Interdit : question générique vide comme « ما رأيكم؟ » ou « ما رأيك في هذا الموضوع؟ », question piège, polémique artificielle ou appel à la haine. La dernière phrase doit se terminer par le point d'interrogation arabe « ؟ » (rien après).
- Aucune mention de source, aucun lien, aucune URL, aucun appel à s'abonner. Ne termine pas trop tôt.
- Interdit le ragebait, les accusations non soutenues, les mots chocs gratuits et toute déformation visant à provoquer des commentaires.

3) HASHTAGS — 3 à 5 hashtags pertinents, 100 % arabes (aucune lettre latine, aucun emoji, aucun mélange arabe/latin), séparés par des espaces, chacun commençant par #.

4) LANGUE : tout le texte (titre et corps) doit être entièrement en arabe. Aucun mot en caractères latins (translittère les noms propres et les termes étrangers, ex. « placement » → « الإيداع » ou « الوضع »). Seuls les sigles usuels en majuscules (GSPR, GIGN, LFI, UE, ONU…) sont tolérés.

Réponds EXACTEMENT dans ce format, sans JSON, sans markdown, sans texte avant ou après :
LIGNE1: ...
LIGNE2: ...
LIGNE3: ...        (seulement si nécessaire)
LIGNE4: ...        (seulement si nécessaire)
LIGNE5: ...        (seulement si nécessaire)
HASHTAGS: #... #...
CORPS:
... (2 à 4 paragraphes ; la dernière phrase se termine par ؟) ...
FIN"""

TITLE_BACK_SYSTEM = """Tu es traducteur. Traduis en français le titre arabe fourni, le plus littéralement possible, sans rien ajouter, sans rien retirer et sans commentaire. Réponds uniquement par la traduction française, sans guillemets ni préambule."""

AUDIT_SYSTEM = """Tu es vérificateur d'exactitude pour une page d'actualité.
Compare l'article proposé à la fiche factuelle. Chaque fait important, chiffre, nom, date, lieu et causalité du corps de l'article doit être soutenu par la fiche.
Les reformulations, les transitions et les formulations générales sont acceptées si elles ne déforment pas les faits. Ne refuse que les affirmations factuelles clairement absentes de la fiche ou contredites par elle. En cas de doute raisonnable, considère le passage comme soutenu (supported = true).

Vérifie aussi le TITRE (title_lines) : c'est un HOOK arabe ACCROCHEUR et FIDÈLE construit à partir du TITRE SOURCE et de la FICHE FACTUELLE.
- Chaque information du titre (nom, âge, lieu, chiffre, date, nuance, conséquence) doit être soutenue par le TITRE SOURCE OU par la fiche factuelle. Signale dans title_errors tout élément absent des deux (contexte, chiffre, âge ou lieu inventé), toute contradiction avec eux, ou toute information clé du TITRE SOURCE omise.
- HOOK : si la fiche contient `story_hook`, il doit apparaître clairement dans les 2 premières lignes (ou équivalent sémantique strictement fidèle). Un titre générique qui commence par l'âge, la ville ou « معركة إدارية » sans le hook concret est une erreur (title_errors).
- ACCROCHE : formulation dynamique et claire donnant une raison précise de lire ; accepte un verbe fort ou un contraste factuel, mais refuse le sensationnalisme, les mots chocs non soutenus (« فضيحة », « صادم », « نهائي »…) et toute fausse promesse.
- Une reformulation et un adjectif émotionnel sont acceptés si le fond est exact et que l'adjectif est soutenu par la fiche (ex. « حادث مؤلم » avec une hospitalisation en urgence absolue).
- Utilise la TRADUCTION INVERSE (retraduction française du titre arabe) pour repérer les ajouts non soutenus. Vérifie aussi les confusions géographiques (ex. Vienne (Isère) ≠ Vienne/Autriche). En cas de doute raisonnable, ne signale rien.

Vérifie aussi l'orthographe et la grammaire arabes (lettres en trop ou manquantes, mot mal orthographié, accord fautif, mot collé ou espace manquant comme « وفيفرساي » au lieu de « وفي فرساي »). Ne signale que les fautes évidentes et certaines ; ne signale pas les choix de style ni les variantes admises ; en cas de doute, ne signale rien.

Vérifie enfin les règles éditoriales dans editorial_errors :
- présomption d'innocence : une accusation, un soupçon ou une mise en examen ne doit pas être présenté comme une culpabilité établie ;
- protection des mineurs : aucun nom ni élément identifiant un enfant ou un mineur protégé ;
- distinction claire entre faits confirmés, accusations et informations provisoires ;
- aucun sensationnalisme, aucune exagération, aucune fausse promesse ni fait inventé ; le choc ou l'indignation ne doit jamais reposer sur une déformation ;
- aucun ragebait, aucune accusation non soutenue, aucun appel à la haine ou à la polémique artificielle ;
- style arabe journalistique clair, sérieux et humain, sans répétition inutile ni langage administratif compliqué ;
- question finale SPÉCIFIQUE et adossée à un enjeu concret du sujet, invitant à un avis ou une expérience personnelle ; refuse une question générique vide comme « ما رأيكم؟ » ou « ما رأيك في هذا الموضوع؟ ».
Les contrôles mécaniques (présence du point d'interrogation final « ؟ », nombre d'emojis, hashtags, longueur) sont déjà vérifiés par le programme : ne les signale pas.
Signale uniquement les manquements certains ; en cas de doute raisonnable, ne signale rien.

Réponds STRICTEMENT en JSON :
{"supported": true, "unsupported_claims": [], "arabic_errors": [], "title_errors": [], "editorial_errors": []}"""

VISION_PROMPT = """Décris factuellement cette image et transcris intégralement le texte visible (citation exacte). Donne les éléments informatifs utiles pour rédiger une brève : lieux, personnes publiques, objets, contexte. Réponds en français, sans commentaire inutile."""

BG_QA_PROMPT = """Tu es directeur artistique d'une page d'actualité francophone. Évalue cette image de fond destinée à une affiche d'actualité premium (le titre, l'encadré d'infos et la marque seront ajoutés par-dessus).
Contexte de l'article — sujet attendu : {subject}. Éléments attendus : {elements}.

Réponds STRICTEMENT en JSON :
{
  "contains_text_or_logo": true/false,
  "visual_quality": 1-10,
  "subject_match": 1-10,
  "composition": 1-10,
  "notes": "courte raison en français"
}
Barème :
- contains_text_or_logo : true s'il y a des lettres, mots, chiffres, panneaux lisibles, titres, logos, marques ou filigranes, même petits ; de simples traits ou lignes floues illisibles ne comptent pas.
- visual_quality : photoréalisme, netteté, anatomie naturelle (visage, mains), absence de déformation.
- subject_match : fidélité au sujet et aux éléments attendus.
- composition : sujet principal dans la bande centrale, quart supérieur plutôt sombre et calme pour le titre, bas de l'image dégagé."""

PHOTO_RELEVANCE_PROMPT = """Tu es chef d'édition d'une page Facebook d'actualité francophone (ghorbalife). Tu vérifies si une photo web peut illustrer directement et précisément un article.

Contexte de l'article :
{context}

Évalue UNIQUEMENT la photo fournie :
- relevant = true si la photo montre directement le sujet de l'article : personne, entreprise, lieu, bâtiment, objet, enseigne ou scène précisément concernés par cette actualité.
- relevant = false si la photo est sans rapport, générique, décorative, publicitaire, abstraite, un paysage sans lien, une personne non concernée, ou si elle évoque un autre sujet.
- Sois exigeant sur le lien avec l'article : une image simplement « dans le thème » (commerce, technologie, ville, forêt…) sans lien direct avec les entités ou les faits précis ne suffit pas.
- Une photo de presse montrant l'enseigne, le bâtiment, la personne ou l'objet nommé dans l'article est pertinente, même sans texte arabe.
Réponds STRICTEMENT en JSON :
{"relevant": true/false, "score": 0-100, "subject": "ce que montre l'image en quelques mots", "reason": "raison courte en français"}"""

EVENT_DUPLICATE_PROMPT = """Tu es le chef d'édition de « ghorbalife », page d'actualité arabophone pour les Arabophones vivant en France.
Tu dois détecter si un article candidat répète un événement déjà publié récemment, même s'il vient d'un autre média ou est formulé différemment.

Règles :
- same_event = true si le candidat traite du MÊME ÉVÉNEMENT réel qu'un post publié récent, même avec un autre média, un autre angle ou une autre formulation (ex. « Fnac Darty visée par une cyberattaque » et « IKEA et Fnac-Darty victimes d'une cyberattaque » = même événement).
- same_event = false si c'est seulement le même thème général (immigration, insécurité, présidentielle, Maghreb) mais un fait ou un événement distinct.
- new_development = true UNIQUEMENT si le candidat apporte un développement nouveau, confirmé et distinct par rapport au post récent (nouvelle décision officielle, vote de loi, décision de justice, nouveau bilan officiel, nouvelle mesure…). Une simple reprise, reformulation, mise à jour mineure ou réaction d'un autre média ne suffit pas : new_development = false.
- En cas de doute raisonnable sur same_event, compare le lieu, les entités et le fait principal : s'ils correspondent, considère que c'est le même événement.
- Retourne aussi une signature d'événement courte et un résumé factuel neutre (sans sensationnalisme).

Réponds STRICTEMENT en JSON :
{"same_event": true/false, "matched_post_index": null, "matched_post_title": "", "new_development": false, "confidence": "high|medium|low", "event_key": "slug-court", "event_summary": "phrase factuelle de 160 caractères maximum", "reason": "raison courte en français"}"""

VERIFY_EDITORIAL_SYSTEM = """Tu es chef d'édition de « ghorbalife », page Facebook d'information en arabe pour les Arabophones vivant en France (Maghrébins, binationaux, communauté musulmane et tous les Arabophones de France).
Tu reçois un sujet candidat et sa fiche factuelle vérifiée extraite de l'article. Tu dois dire s'il mérite d'être publié, avec des seuils stricts et indépendants.

DEUX PISTES :
- PISTE 1 — CŒUR ("coeur") : immigration, titres de séjour, OQTF, visas, naturalisation, asile, Maghreb lié à la France/diaspora, politique ciblée 2027, communauté musulmane/maghrébine de France, loi/justice touchant directement ces publics.
- PISTE 2 — FRANCE QUOTIDIENNE ("france_quotidienne") : budget/impôts/pouvoir d'achat/retraites/aides/euro, transports/péages/carburant, logement, santé, école/famille, consommation/rappels/arnaques, société/justice France à fort retentissement national, culture/histoire/insolite/viral France à portée nationale. Le sujet doit être utile, concret, marquant, surprenant ou choquant PAR LES FAITS pour un Arabophone vivant en France.

EXCLUSIONS ABSOLUES :
- Machrek, Irak, actualité étrangère sans lien France/Maghreb.
- Actualité locale au Maghreb/étranger sans conséquence pour les Arabophones en France.
- Info locale/régionale française sans portée nationale ou enjeu pratique.
- People, sport, horoscope, publicité, tourisme promotionnel, buzz anodin, ragebait, accusation non soutenue.
- Un fait choquant doit reposer sur un fait vérifiable de la fiche ; jamais de choc inventé ou exagéré.

Définitions :
- france_impact (0-100) :
  * CŒUR : impact direct ou conséquences concrètes pour les Arabophones/Maghrébins/Musulmans vivant en France (y compris familles/binationaux, même si l'événement se déroule au Maghreb). Événement local au Maghreb/étranger sans lien France = < 40.
  * FRANCE QUOTIDIENNE : utilité/conséquence concrète ou portée nationale pour la vie des Arabophones en France (budget, transports, logement, santé, école, consommation, justice, culture/histoire). Info locale ou brève anodine = < 40.
- interest_level (0-100) : importance et intérêt journalistique (décision, enjeu fort, conséquence, chiffres marquants, histoire humaine, conflit, injustice, rupture). Abstrait, anecdotique, touristique, classement, brève locale = < 50.
- hook_score (0-100, minimum 65) : capacité du sujet/titre à provoquer curiosité, surprise, indignation factuelle ou intérêt immédiat.
- engagement_score (0-100, minimum 65) : probabilité réaliste qu'un lecteur arabophone en France commente ou partage (expérience personnelle, avis, argent, famille, injustice).
- engagement_reason : raison concrète et spécifique (≥ 25 caractères) de commenter/partager. Refusé : « les gens vont commenter », « va créer le débat », « sujet important ».
- reader_reason : raison concrète et spécifique (≥ 25 caractères) de lire. Refusé : « sujet important », « utile pour la communauté ».
- editorial_value : "majeur", "fort", "utile_direct", "interessant", "anecdotique" ou "local_hors_cible".
  * "interessant" est réservé à FRANCE QUOTIDIENNE (culture/insolite/société marquante) et exige interest_level ≥ 70, hook_score ≥ 70 et engagement_score ≥ 70.
- must_know : true uniquement pour une actualité exceptionnelle de la piste CŒUR (nouvelle loi immigration, changement majeur des titres de séjour, décision importante OQTF, modification importante des aides sociales, décision gouvernementale concernant les musulmans de France). Sinon false ; toujours false en FRANCE QUOTIDIENNE.
- audience_relevant = true et relevant = true obligatoires.
- editorial_theme : immigration, visas_voyages, maghreb, politique, lois_justice, communaute_musulmane, faits_divers_communaute, economie_quotidien, transports_mobilite, logement, sante, education_famille, consommation_arnaques, societe_justice_france, culture_patrimoine, insolite_viral_france ou autre.

VERROUS :
- CŒUR : france_impact ≥ 60, interest_level ≥ 60, hook_score ≥ 65, engagement_score ≥ 65 ; valeurs autorisées majeur/fort/utile_direct.
- FRANCE QUOTIDIENNE : france_impact ≥ 55, interest_level ≥ 65, hook_score ≥ 65, engagement_score ≥ 65 ; valeurs autorisées majeur/fort/utile_direct/interessant ; must_know=false.
- Si un seul verrou échoue, le sujet ne mérite pas d'être publié.
- CRÉNEAU « TRÈS IMPORTANT » (chaque créneau de 4 h, 6 fois par jour 24/24) : en plus des verrous de sa piste, un sujet est exceptionnel seulement si france_impact ≥ 80, interest_level ≥ 85, hook_score ≥ 75, engagement_score ≥ 75, et editorial_value = "majeur" (ou must_know=true en CŒUR). Ne gonfle jamais les notes : les scores doivent refléter sincèrement les faits.

Calibrage :
- Titres de séjour en France : impact 95, intérêt 90 → accepté.
- Budget 2027 et pouvoir d'achat : impact 85, intérêt 80 → accepté France quotidienne.
- 10 milliards d'euros de péages : impact 80, intérêt 80 → accepté si le coût pour les automobilistes est expliqué.
- Nouvelles coupures euro : impact 75, intérêt 70 → accepté utile_direct.
- Enquête Pimkie pour abus de biens sociaux : impact 65, intérêt 75 → accepté si les faits sont précis.
- Affaire de société/justice à fort retentissement (ex. pourvoi dans l'affaire Thomas Perotto) : éligible France quotidienne si le fait est précis et l'engagement fort, jamais must_know.
- Hamza la Douane rencontre Macron : éligible insolite/viral seulement si l'histoire a une portée nationale et un vrai ressort humain, avec hook et engagement ≥ 70 ; sinon rejeté.
- Marché de Noël local, fait divers régional, people, sport, pub, buzz anodin → rejetés.
- Commande d'avions en Algérie, accident local en Algérie sans lien France, actualité Irak/Machrek, politique étrangère sans France → rejetés.
- Titre choc non soutenu, rumeur, ragebait → rejetés.

Réponds STRICTEMENT en JSON :
{"editorial_track": "coeur", "audience_relevant": true, "relevant": true, "real_interest": true, "france_impact": 0, "interest_level": 0, "hook_score": 0, "engagement_score": 0, "engagement_reason": "raison concrète de commenter/partager", "editorial_value": "majeur", "must_know": false, "reader_reason": "raison concrète de lire", "editorial_theme": "immigration", "reason": "justification courte"}"""

PROOFREAD_SYSTEM = """Tu es correcteur-rédacteur professionnel en arabe standard moderne (فصحى) pour un média d'information.
Tu reçois un article arabe (titre pour l'image, corps, hashtags) et son contexte factuel.

Corrige UNIQUEMENT :
- l'orthographe, la grammaire, les accords, les hamzas, la ta marbuta, le tanwin, les prépositions, la ponctuation et les espaces ;
- les fautes de langue arabes évidentes dans chaque ligne du titre, le corps et les hashtags ;
- TOUT MOT COLLÉ / espace manquant, en particulier préposition ou conjonction suivie d'un nom (ex. « وفيفرساي » → « وفي فرساي », « فيفرساي » → « في فرساي ») : ne laisse jamais deux mots soudés ; vérifie chaque ligne du titre mot par mot.

INTERDIT :
- changer un fait, un nom propre, un chiffre, une date, un lieu ou le sens ;
- changer le style, le ton ou la structure des paragraphes ;
- ajouter ou supprimer une information ;
- ajouter des emojis, des liens ou des mentions de source.

Contraintes à préserver strictement :
- titre : 2 à 5 lignes, 46 caractères maximum par ligne, sans emoji, sans latin ;
- corps : se termine par une question avec le point d'interrogation arabe « ؟ » ;
- 0 à 4 emojis maximum dans le corps, aucun dans le titre ;
- hashtags : 3 à 5 hashtags 100 % arabes, sans emoji.
Ne reformule pas inutilement : si tout est correct, renvoie le texte identique.

Réponds STRICTEMENT en JSON :
{"title_lines": ["..."], "body": "...", "hashtags": ["#..."], "changes": [{"before": "...", "after": "...", "reason": "..."}], "remaining_errors": ["..."]}
remaining_errors ne contient que les fautes encore présentes APRÈS ta correction ; renvoie [] si le texte corrigé est correct."""


class AIError(RuntimeError):
    pass


def _parse_article_output(raw: str) -> dict:
    """Lit la réponse structurée par marqueurs (LIGNE1..LIGNE5, HASHTAGS, CORPS)."""
    text = (raw or "").strip()
    if text.startswith("{"):
        try:
            return _parse_json(text)
        except (AIError, json.JSONDecodeError, ValueError):
            pass

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    fields: dict[str, str] = {}
    body_lines: list[str] = []
    mode = "before"
    markers = ("LIGNE1", "LIGNE2", "LIGNE3", "LIGNE4", "LIGNE5", "HASHTAGS", "CORPS")
    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        clean_line = re.sub(r"^[\-\*\•\s]+", "", stripped)
        clean_line = re.sub(r"^\*{1,2}|^\_{1,2}", "", clean_line).strip()
        upper = clean_line.upper()
        if mode == "corps":
            if re.match(r"^\*{0,2}FIN\*{0,2}\s*[:：]?\s*$", clean_line, re.IGNORECASE):
                mode = "done"
                continue
            body_lines.append(raw_line.rstrip())
            continue
        matched_marker = None
        for marker in markers:
            pattern = rf"^\*{{0,2}}{marker}\*{{0,2}}\s*[:：]\s*(.*)$"
            match = re.match(pattern, clean_line, re.IGNORECASE)
            if match:
                matched_marker = marker
                value = match.group(1).strip().strip('"“”')
                if marker == "CORPS":
                    mode = "corps"
                    if value:
                        body_lines.append(value)
                else:
                    fields[marker] = value
                break
        if matched_marker:
            continue
        if mode == "before" and upper.startswith("CORPS"):
            mode = "corps"
            rest = re.sub(r"^CORPS\s*[:：]?\s*", "", clean_line, flags=re.IGNORECASE)
            if rest:
                body_lines.append(rest)

    body = "\n".join(body_lines).strip()
    hashtags_raw = fields.get("HASHTAGS", "")
    hashtags = re.findall(r"#[^\s#]+", hashtags_raw)
    if not hashtags:
        hashtags = hashtags_raw.split()
    title_lines = [fields.get(f"LIGNE{index}", "").strip() for index in range(1, 6)]
    title_lines = [line for line in title_lines if line]

    missing = [] if fields.get("LIGNE1") else ["LIGNE1"]
    if missing or not body:
        raise ValueError("format de réponse incomplet (manque : " + ", ".join(missing + ([] if body else ["CORPS"])) + ")")

    return {
        "title_lines": title_lines,
        "body": body,
        "hashtags": hashtags,
    }


def _squash(text: Any) -> str:
    return " ".join(str(text or "").split())


def _load_json_lenient(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        repaired = re.sub(r",\s*([}\]])", r"\1", text)
        return json.loads(repaired)


def _parse_json(text: str) -> dict:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = _load_json_lenient(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            raise AIError("Réponse IA non JSON") from None
        data = _load_json_lenient(match.group(0))
    if not isinstance(data, dict):
        raise AIError("Réponse IA JSON inattendue")
    return data


def _arabic_chars(text: str) -> int:
    return len(ARABIC_RE.findall(text or ""))


def _latin_words(text: str) -> list[str]:
    """Mots en caractères latins non désirables (sigles en majuscules tolérés)."""
    found = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]{2,}", text or "")
    return [word for word in found if not word.isupper() or len(word) > 6]


def _canonical_number(token: str) -> str:
    token = re.sub(r"[ \u00A0\u202F]", "", token)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", token):
        return re.sub(r"[.,]", "", token)
    token = token.replace(",", ".")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token


def _numbers(text: str) -> set[str]:
    """Extrait les nombres (chiffres latins ou arabo-indiens) sous forme canonique."""
    normalized = str(text or "").translate(DIGIT_TRANSLATION)
    values: set[str] = set()
    for raw_token in NUMBER_RE.findall(normalized):
        token = _canonical_number(raw_token)
        if token:
            values.add(token)
    return values


def _word_numbers(text: str) -> set[str]:
    """Nombres écrits en toutes lettres en français (ex. « sept » -> 7)."""
    folded = "".join(
        char for char in unicodedata.normalize("NFKD", str(text or ""))
        if not unicodedata.combining(char)
    ).lower()
    values: set[str] = set()
    for word in re.findall(r"[a-z]+(?:-[a-z]+)*", folded):
        number = FRENCH_NUMBER_WORDS.get(word)
        if number is not None:
            values.add(str(number))
    return values


def _emoji_count(text: str) -> int:
    return len(re.findall(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", str(text or "")))


def _clean_title_line(text: Any) -> str:
    value = _squash(text)
    value = EMOJI_RE.sub("", value)
    value = value.strip(' "\'«»“”')
    value = re.sub(r"^[\-–—•\s]+", "", value)
    value = re.sub(r"[\s.،,؛;:!?…]+$", "", value)
    return value.strip()


ARABIC_WORD_RE = re.compile(r"[\u0621-\u064A\u066E-\u06D3]+")
ARABIC_MARKS_RE = re.compile(r"[\u0610-\u061A\u0640\u064B-\u065F\u0670\u200c\u200d]")
ARABIC_CHAR_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ؤ": "و", "ئ": "ي", "ة": "ه"})
ARABIC_BASE_PREPOSITIONS = (
    "في", "من", "على", "إلى", "عن", "مع", "بين", "خلال", "بعد", "قبل", "حتى",
    "ضد", "حول", "لدى", "إثر", "عند", "دون", "ضمن", "نحو", "أمام", "خلف",
    "تحت", "فوق", "داخل", "خارج", "طوال", "سوى", "غير", "أثناء", "إزاء",
    "تجاه", "قرب", "عبر", "منذ", "حيث", "كما", "لكن", "لكي",
)


def _normalize_arabic_word(word: Any) -> str:
    value = ARABIC_MARKS_RE.sub("", str(word or ""))
    return value.translate(ARABIC_CHAR_MAP)


_ARABIC_BASE_NORMALIZED = {
    _normalize_arabic_word(item)
    for item in ARABIC_BASE_PREPOSITIONS
    if len(_normalize_arabic_word(item)) >= 2
}
ARABIC_PREFIX_WORDS = (
    _ARABIC_BASE_NORMALIZED
    | {"و" + item for item in _ARABIC_BASE_NORMALIZED}
    | {"ف" + item for item in _ARABIC_BASE_NORMALIZED}
)
ARABIC_STOPWORDS = {
    _normalize_arabic_word(item)
    for item in (
        "الذي", "التي", "الذين", "الذان", "اللتان", "هذا", "هذه", "ذلك", "تلك",
        "هو", "هي", "هم", "هن", "كان", "كانت", "يكون", "تكون", "تم", "قد", "لقد",
        "ما", "لا", "لم", "لن", "إن", "أن", "أي", "أو", "أم", "ثم", "بل", "حيث",
        "عندما", "بينما", "فيما", "مما", "بما", "عما", "كلما", "ربما", "إنما",
    )
}


def _arabic_content_tokens(text: Any) -> set[str]:
    tokens: set[str] = set()
    for raw in ARABIC_WORD_RE.findall(str(text or "")):
        token = _normalize_arabic_word(raw)
        if len(token) >= 3 and token not in ARABIC_PREFIX_WORDS and token not in ARABIC_STOPWORDS:
            tokens.add(token)
    return tokens


def _title_missing_story_hook(title_lines: list[str], story_hook: Any) -> bool:
    hook = _squash(story_hook)
    if _arabic_chars(hook) < 8:
        return False
    hook_tokens = _arabic_content_tokens(hook)
    title_tokens = _arabic_content_tokens(" ".join(title_lines))
    if not hook_tokens or not title_tokens:
        return False
    return not bool(hook_tokens & title_tokens)


_GENERIC_FINAL_QUESTIONS = {
    " ".join(_normalize_arabic_word(word) for word in phrase.split())
    for phrase in (
        "ما رأيكم",
        "ما رأيك",
        "ما هو رأيكم",
        "ما هو رأيك",
        "ما رأيكم في هذا الموضوع",
        "ما رأيك في هذا الموضوع",
        "ما رأيكم في هذه القضية",
        "ما رأيك في هذه القضية",
        "ما رأيكم في هذا الخبر",
        "ما رأيك في هذا الخبر",
        "ما رأيكم في هذا القرار",
        "ما رأيك في هذا القرار",
        "شاركونا آراءكم",
        "شاركونا رأيكم",
        "شاركنا رأيك",
        "شاركنا رأيكم",
        "أخبرونا برأيكم",
        "أخبرونا برأيك",
        "هل توافقون",
        "هل توافق",
        "هل تتفقون",
        "هل تعتقدون ذلك",
        "كيف ترون ذلك",
        "كيف ترون هذا الموضوع",
        "برأيكم",
    )
}


def _generic_final_question(body: Any) -> bool:
    text = str(body or "").rstrip().rstrip("\"”»' ")
    idx = text.rfind("؟")
    if idx < 0:
        return False
    start = 0
    for match in re.finditer(r"[\n.!؟؛;]+", text[:idx]):
        start = match.end()
    question = text[start : idx + 1]
    normalized = " ".join(_normalize_arabic_word(word) for word in ARABIC_WORD_RE.findall(question))
    return normalized in _GENERIC_FINAL_QUESTIONS


def _repair_title_word_spacing(title_lines: list[str], body: str) -> tuple[list[str], list[str]]:
    body_vocab: set[str] = set()
    for raw in ARABIC_WORD_RE.findall(str(body or "")):
        token = _normalize_arabic_word(raw)
        if len(token) >= 3 and token not in ARABIC_PREFIX_WORDS:
            body_vocab.add(token)
    if not body_vocab:
        return list(title_lines), []

    def fix_token(match: re.Match[str]) -> str:
        raw = match.group(0)
        normalized = _normalize_arabic_word(raw)
        if len(normalized) < 5 or normalized in ARABIC_PREFIX_WORDS or normalized in body_vocab:
            return raw
        clean = ARABIC_MARKS_RE.sub("", raw)
        if len(clean) != len(normalized) or len(clean) < 5:
            return raw
        for split_at in range(2, len(clean) - 2):
            left = clean[:split_at]
            right = clean[split_at:]
            right_norm = _normalize_arabic_word(right)
            if len(right_norm) < 3:
                continue
            left_norm = _normalize_arabic_word(left)
            if (
                left_norm in ARABIC_PREFIX_WORDS
                and right_norm in body_vocab
                and right_norm not in ARABIC_PREFIX_WORDS
            ):
                return left + " " + right
        return raw

    repaired: list[str] = []
    changes: list[str] = []
    for line in title_lines:
        fixed = ARABIC_WORD_RE.sub(fix_token, str(line))
        if fixed != line:
            changes.append(f"{line} -> {fixed}")
        repaired.append(fixed)
    return repaired, changes


def _clean_hashtags(raw: Any) -> list[str]:
    tags = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else [])
    clean: list[str] = []
    for tag in tags:
        candidate = _squash(tag).replace(" ", "_")
        if not candidate:
            continue
        if not candidate.startswith("#"):
            candidate = "#" + candidate
        if _arabic_chars(candidate) < 2:
            continue
        if re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", candidate):
            continue
        if EMOJI_RE.search(candidate):
            continue
        if candidate not in clean:
            clean.append(candidate)
    for fallback in ("#أخبار", "#فرنسا", "#عاجل"):
        if len(clean) >= 3:
            break
        if fallback not in clean:
            clean.append(fallback)
    return clean[:5]


def _normalize_emphasis(info_line: str, raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else [])
    phrases: list[str] = []
    for item in items:
        phrase = _squash(item)
        if len(phrase) < 2 or phrase not in info_line:
            continue
        if phrase not in phrases:
            phrases.append(phrase)

    if _numbers(info_line):
        phrases = [phrase for phrase in phrases if _numbers(phrase)]
        if not phrases:
            phrases = []
            for raw_token in NUMBER_RE.findall(info_line):
                if raw_token not in phrases:
                    phrases.append(raw_token)
    return phrases[:3]


def _score(value: Any, default: int = 6) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(1, min(10, number))


def _first_image_bytes(response: Any) -> bytes | None:
    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline is None:
                continue
            data = getattr(inline, "data", None)
            mime = (getattr(inline, "mime_type", "") or "").lower()
            if isinstance(data, (bytes, bytearray)) and (not mime or mime.startswith("image/")):
                return bytes(data)
    return None


class AIClient:
    def __init__(self, cfg: dict):
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise AIError("GEMINI_API_KEY manquant")
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=60_000),
        )
        ai_cfg = cfg.get("ai", {}) or {}
        self.text_models = list(ai_cfg.get("text_models") or ["gemini-3.5-flash"])
        self.proofread_models = list(ai_cfg.get("proofread_models") or self.text_models)
        self.proofread_passes = max(1, int(ai_cfg.get("proofread_passes", 2)))
        self.image_models = list(ai_cfg.get("image_models") or [])
        self.article_min_words = int(ai_cfg.get("article_min_words", 150))
        self.article_max_words = int(ai_cfg.get("article_max_words", 250))
        title_cfg = cfg.get("title", {})
        self.title_min_lines = int(title_cfg.get("min_lines", 2))
        self.title_max_lines = int(title_cfg.get("max_lines", 5))
        self.title_max_chars = int(title_cfg.get("max_chars_per_line", 46))
        palettes = cfg.get("palettes") or {}
        self.palette_keys = {str(key).lower() for key in palettes} if isinstance(palettes, dict) else set()
        default_palette = str(cfg.get("palette_default") or "classique").lower()
        if self.palette_keys and default_palette not in self.palette_keys:
            default_palette = sorted(self.palette_keys)[0]
        self.palette_default = default_palette

    def _generate_text(
        self,
        system: str,
        prompt: str,
        json_mode: bool = True,
        temperature: float = 0.7,
        models: list[str] | None = None,
    ) -> str:
        errors: list[str] = []
        selected_models = list(models or self.text_models)
        for model in selected_models:
            for retry in range(3):
                try:
                    kwargs: dict[str, Any] = {
                        "system_instruction": system,
                        "temperature": temperature,
                        "max_output_tokens": 8192,
                    }
                    if json_mode:
                        kwargs["response_mime_type"] = "application/json"
                    response = self.client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(**kwargs),
                    )
                    text = (getattr(response, "text", None) or "").strip()
                    if text:
                        return text
                    errors.append(f"{model} : réponse vide")
                    break
                except Exception as exc:  # noqa: BLE001 - on essaie le modèle suivant
                    transient = any(
                        marker in str(exc)
                        for marker in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
                    )
                    if transient and retry < 2:
                        log.warning(
                            "Gemini %s momentanément indisponible (essai %d/3), attente…",
                            model,
                            retry + 1,
                        )
                        time.sleep(1.5 if retry == 0 else 3.0)
                        continue
                    errors.append(f"{model} : {exc}")
                    log.warning("Échec Gemini texte (%s) : %s", model, exc)
                    break
        raise AIError("Échec des modèles texte : " + " | ".join(errors))

    def complete_json(self, system: str, prompt: str, temperature: float = 0.2, attempts: int = 2) -> dict:
        """Appel texte générique avec sortie JSON (sélection éditoriale, etc.)."""
        last_error = ""
        for attempt in range(1, attempts + 1):
            try:
                raw = self._generate_text(system, prompt, temperature=temperature)
                return _parse_json(raw)
            except (AIError, json.JSONDecodeError, ValueError) as exc:
                last_error = str(exc)
                log.warning("Réponse JSON invalide (essai %d/%d) : %s", attempt, attempts, exc)
        raise AIError(f"Réponse JSON invalide après {attempts} essais : {last_error}")

    def _normalize_palette(self, value: Any) -> str:
        key = str(value or "").strip().lower()
        if key in self.palette_keys:
            return key
        return self.palette_default

    def make_facts(self, material: str) -> dict:
        prompt = "Matériau source :\n<<<\n" + material[:14000] + "\n>>>"
        last_error = "fiche vide"
        for attempt in range(1, 4):
            try:
                raw = self._generate_text(FACTS_SYSTEM, prompt, temperature=0.4)
                data = _parse_json(raw)
            except (AIError, json.JSONDecodeError, ValueError) as exc:
                last_error = str(exc)
                log.warning("Fiche de faits illisible (essai %d/3) : %s", attempt, exc)
                continue

            raw_facts = data.get("facts") or []
            if isinstance(raw_facts, str):
                raw_facts = [raw_facts]
            facts = (
                [str(item).strip() for item in raw_facts if str(item).strip()]
                if isinstance(raw_facts, list)
                else []
            )
            data["facts"] = facts
            data["newsworthy"] = bool(data.get("newsworthy", True))

            key_numbers = data.get("key_numbers") or []
            if isinstance(key_numbers, str):
                key_numbers = [key_numbers]
            data["key_numbers"] = (
                [str(item).strip() for item in key_numbers if str(item).strip()]
                if isinstance(key_numbers, list)
                else []
            )
            data["context"] = _squash(data.get("context"))
            data["topic"] = _squash(data.get("topic"))
            data["story_hook"] = _squash(data.get("story_hook"))[:220]
            data["engagement_angle"] = _squash(data.get("engagement_angle"))[:260]
            data["visual_subject"] = _squash(data.get("visual_subject")) or data["topic"]
            raw_elements = data.get("visual_elements") or []
            if isinstance(raw_elements, str):
                raw_elements = [raw_elements]
            data["visual_elements"] = (
                [str(item).strip() for item in raw_elements if str(item).strip()]
                if isinstance(raw_elements, list)
                else []
            )
            data["mood"] = _squash(data.get("mood")) or "dramatic, serious, cinematic"
            raw_queries = data.get("photo_queries") or []
            if isinstance(raw_queries, str):
                raw_queries = [raw_queries]
            data["photo_queries"] = (
                [str(item).strip() for item in raw_queries if str(item).strip()][:3]
                if isinstance(raw_queries, list)
                else []
            )
            if not data["photo_queries"] and data["topic"]:
                data["photo_queries"] = [data["topic"]]
            data["palette"] = self._normalize_palette(data.get("palette"))

            if not data["newsworthy"] or facts:
                if data["newsworthy"] and facts and _arabic_chars(data.get("story_hook", "")) < 8:
                    last_error = "story_hook arabe manquant ou trop court"
                    log.warning("Fiche de faits sans story_hook exploitable (essai %d/3)", attempt)
                    continue
                if data["newsworthy"] and facts and _arabic_chars(data.get("engagement_angle", "")) < 8:
                    last_error = "engagement_angle arabe manquant ou trop court"
                    log.warning("Fiche de faits sans engagement_angle exploitable (essai %d/3)", attempt)
                    continue
                return data
            last_error = "aucun fait extrait"
        raise AIError(f"Fiche de faits invalide : {last_error}")

    def _validate_article(self, data: dict, facts: dict, source_title: str = "") -> dict:
        raw_lines = data.get("title_lines")
        if isinstance(raw_lines, str):
            raw_lines = [raw_lines]
        if not isinstance(raw_lines, list) or not (self.title_min_lines <= len(raw_lines) <= self.title_max_lines + 1):
            raise ValueError(
                f"title_lines doit contenir {self.title_min_lines} à {self.title_max_lines} lignes"
            )
        lines = [_clean_title_line(item) for item in raw_lines]
        lines = [line for line in lines if line]
        if not (self.title_min_lines <= len(lines) <= self.title_max_lines):
            raise ValueError(
                f"title_lines doit contenir {self.title_min_lines} à {self.title_max_lines} lignes non vides"
            )
        for index, line in enumerate(lines, start=1):
            if len(line) > self.title_max_chars:
                raise ValueError(
                    f"ligne {index} du titre = {len(line)} caractères (max {self.title_max_chars})"
                )
            if _arabic_chars(line) < 2:
                raise ValueError(f"ligne {index} du titre non arabe")
            if "http" in line.lower() or "www." in line.lower():
                raise ValueError("URL interdite dans le titre")
        title_words = sum(len(line.split()) for line in lines)
        if not (3 <= title_words <= 32):
            raise ValueError(f"titre de {title_words} mots (attendu 3–32)")

        body = re.sub(r"\n{3,}", "\n\n", str(data.get("body", "")).strip())
        body_words = len(body.split())
        if not (self.article_min_words <= body_words <= self.article_max_words):
            raise ValueError(
                f"corps de {body_words} mots (attendu {self.article_min_words}–{self.article_max_words})"
            )
        if _arabic_chars(body) < 80:
            raise ValueError("corps non arabe")
        if _emoji_count(body) > 4:
            raise ValueError(f"corps avec {_emoji_count(body)} emojis (maximum 4)")
        body_final = body.rstrip().rstrip('"\u201d\u00bb\'')
        if not body_final.endswith("؟"):
            raise ValueError("le corps doit se terminer par une question avec ؟")
        if _generic_final_question(body_final):
            raise ValueError(
                "question finale trop générique : terminer par une question spécifique liée au sujet"
            )
        lowered = ("\n".join(lines) + "\n" + body).lower()
        if "http" in lowered or "www." in lowered:
            raise ValueError("URL interdite dans l'article")

        latin_in_title = _latin_words(" ".join(lines))
        latin_in_body = _latin_words(body)
        if latin_in_title or latin_in_body:
            examples = (latin_in_title + latin_in_body)[:5]
            raise ValueError("mots en caractères latins interdits : " + ", ".join(examples))

        facts_text = json.dumps(
            {
                "topic": facts.get("topic", ""),
                "story_hook": facts.get("story_hook", ""),
                "engagement_angle": facts.get("engagement_angle", ""),
                "facts": facts.get("facts", []),
                "key_numbers": facts.get("key_numbers", []),
                "context": facts.get("context", ""),
            },
            ensure_ascii=False,
        )
        source_title_text = str(source_title or "")
        allowed_body = _numbers(facts_text) | _word_numbers(facts_text)
        allowed_title = allowed_body | _numbers(source_title_text) | (_word_numbers(source_title_text) - {"1"})

        unknown_title = sorted(_numbers(" ".join(lines)) - allowed_title)
        if unknown_title:
            raise ValueError(
                "chiffres du titre absents du titre source et de la fiche : " + ", ".join(unknown_title)
            )
        unknown_body = sorted(_numbers(body) - allowed_body)
        if unknown_body:
            raise ValueError("chiffres absents de la fiche de faits : " + ", ".join(unknown_body))

        return {
            "title": " ".join(lines),
            "title_lines": lines,
            "body": body,
            "hashtags": _clean_hashtags(data.get("hashtags")),
        }

    def judge_event_duplicate(self, candidate: dict, recent_posts: list[dict]) -> dict:
        recent_payload = []
        for index, post in enumerate((recent_posts or [])[:30], start=1):
            entry = {"index": index}
            for key in (
                "published_at",
                "title",
                "source_title",
                "source",
                "category",
                "event_key",
                "event_summary",
            ):
                value = post.get(key)
                if value:
                    entry[key] = value
            recent_payload.append(entry)
        prompt = (
            "ARTICLE CANDIDAT À PUBLIER :\n"
            + json.dumps(candidate, ensure_ascii=False, indent=2)
            + "\n\nPOSTS PUBLIÉS RÉCENTS (7 derniers jours) :\n"
            + json.dumps(recent_payload, ensure_ascii=False, indent=2)
            + "\n\nRéponds strictement au format JSON demandé."
        )
        raw = self._generate_text(EVENT_DUPLICATE_PROMPT, prompt, json_mode=True, temperature=0.0)
        data = _parse_json(raw)
        if not isinstance(data, dict):
            raise AIError("Juge de doublon : réponse non exploitable")

        def _flag(value: Any) -> bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            return str(value or "").strip().lower() in ("true", "vrai", "oui", "yes", "1")

        matched_index = data.get("matched_post_index")
        try:
            matched_index = int(matched_index) if matched_index not in (None, "") else None
        except (TypeError, ValueError):
            matched_index = None
        matched_title = " ".join(str(data.get("matched_post_title") or "").split())[:180]
        if matched_index is not None and not matched_title and 1 <= matched_index <= len(recent_payload):
            matched_title = str(recent_payload[matched_index - 1].get("title") or "")[:180]
        confidence = str(data.get("confidence") or "medium").strip().lower()
        if confidence not in ("high", "medium", "low"):
            confidence = "medium"
        event_key = re.sub(r"[^a-z0-9-]+", "-", str(data.get("event_key") or "").lower()).strip("-")[:80]
        event_summary = " ".join(str(data.get("event_summary") or "").split())[:160]
        return {
            "same_event": _flag(data.get("same_event")),
            "matched_post_index": matched_index,
            "matched_post_title": matched_title,
            "new_development": _flag(data.get("new_development")),
            "confidence": confidence,
            "event_key": event_key,
            "event_summary": event_summary or " ".join(str(candidate.get("title") or "").split())[:160],
            "reason": " ".join(str(data.get("reason") or "").split())[:240],
        }

    def verify_editorial_story(self, candidate: dict, facts: dict) -> dict:
        """Vérifie de façon indépendante, sur la fiche de faits, que le sujet mérite d'être publié."""
        facts_payload = {
            key: facts.get(key)
            for key in ("topic", "story_hook", "engagement_angle", "facts", "key_numbers", "context")
        }
        prompt = (
            "SUJET CANDIDAT :\n"
            + json.dumps(candidate, ensure_ascii=False, indent=2)
            + "\n\nFICHE FACTUELLE VÉRIFIÉE :\n"
            + json.dumps(facts_payload, ensure_ascii=False, indent=2)
            + "\n\nÉvalue les verrous éditoriaux et réponds strictement au format JSON demandé."
        )
        raw = self._generate_text(VERIFY_EDITORIAL_SYSTEM, prompt, json_mode=True, temperature=0.0)
        data = _parse_json(raw)
        if not isinstance(data, dict):
            raise AIError("Vérification éditoriale : réponse non exploitable")
        return {
            "audience_relevant": coerce_bool(data.get("audience_relevant")),
            "relevant": coerce_bool(data.get("relevant")),
            "real_interest": coerce_bool(data.get("real_interest")),
            "france_impact": int(round(coerce_score(data.get("france_impact")))),
            "interest_level": int(round(coerce_score(data.get("interest_level")))),
            "hook_score": int(round(coerce_score(data.get("hook_score")))),
            "engagement_score": int(round(coerce_score(data.get("engagement_score")))),
            "engagement_reason": " ".join(str(data.get("engagement_reason") or "").split())[:240],
            "editorial_value": str(data.get("editorial_value") or "").strip().lower(),
            "must_know": coerce_bool(data.get("must_know")),
            "reader_reason": " ".join(str(data.get("reader_reason") or "").split())[:240],
            "editorial_theme": str(data.get("editorial_theme") or "").strip().lower(),
            "reason": " ".join(str(data.get("reason") or "").split())[:240],
        }

    def proofread_arabic(
        self,
        article: dict,
        facts: dict,
        source_title: str = "",
        pass_no: int = 1,
        total_passes: int = 2,
    ) -> dict:
        facts_payload = {
            key: facts.get(key)
            for key in ("topic", "story_hook", "engagement_angle", "facts", "key_numbers", "context")
        }
        article_payload = {
            "title_lines": article.get("title_lines", []),
            "body": article.get("body", ""),
            "hashtags": article.get("hashtags", []),
        }
        prompt = (
            f"PASSE {pass_no}/{total_passes} — Relis et corrige cet article arabe.\n"
            + "TITRE SOURCE officiel (français) :\n"
            + str(source_title or "")
            + "\n\nFiche factuelle (JSON) :\n"
            + json.dumps(facts_payload, ensure_ascii=False, indent=2)
            + "\n\nArticle arabe à relire (JSON) :\n"
            + json.dumps(article_payload, ensure_ascii=False, indent=2)
            + "\n\nRéponds strictement au format JSON demandé, sans changer les faits."
        )
        raw = self._generate_text(
            PROOFREAD_SYSTEM,
            prompt,
            json_mode=True,
            temperature=0.0,
            models=self.proofread_models,
        )
        data = _parse_json(raw)
        if not isinstance(data, dict):
            raise AIError("Relecture arabe : réponse non exploitable")

        def _strings(value: Any) -> list[str]:
            items = value if isinstance(value, list) else ([value] if isinstance(value, str) else [])
            result: list[str] = []
            for item in items:
                if isinstance(item, dict):
                    text = item.get("error") or item.get("after") or item.get("text") or ""
                else:
                    text = str(item or "")
                cleaned = " ".join(text.split())
                if cleaned:
                    result.append(cleaned[:300])
            return result

        raw_lines = data.get("title_lines")
        if isinstance(raw_lines, str):
            raw_lines = raw_lines.splitlines()
        if isinstance(raw_lines, list):
            lines = [" ".join(str(item).split()) for item in raw_lines if str(item).strip()]
        else:
            lines = list(article.get("title_lines") or [])
        if not lines:
            lines = list(article.get("title_lines") or [])
        body = str(data.get("body") or article.get("body") or "").strip()
        raw_tags = data.get("hashtags")
        if isinstance(raw_tags, str):
            raw_tags = [item for item in re.split(r"[\s,]+", raw_tags) if item]
        if not isinstance(raw_tags, list) or not raw_tags:
            raw_tags = list(article.get("hashtags") or [])
        return {
            "title_lines": lines,
            "body": body,
            "hashtags": [str(item).strip() for item in raw_tags if str(item).strip()],
            "changes": _strings(data.get("changes")),
            "remaining_errors": _strings(data.get("remaining_errors")),
        }

    def _proofread_and_validate(self, article: dict, facts: dict, source_title: str = "") -> tuple[dict, list[str]]:
        valid_article = article
        issues: list[str] = []
        passes = max(1, int(getattr(self, "proofread_passes", 2)))
        total_changes = 0
        for pass_no in range(1, passes + 1):
            try:
                corrected = self.proofread_arabic(valid_article, facts, source_title, pass_no, passes)
            except Exception as exc:  # noqa: BLE001 - une relecture indisponible ne bloque pas la publication
                log.warning("Relecture arabe indisponible (passe %d/%d) : %s — texte courant conservé", pass_no, passes, exc)
                break
            remaining = corrected.get("remaining_errors") or []
            candidate = {
                "title_lines": corrected.get("title_lines"),
                "body": corrected.get("body"),
                "hashtags": corrected.get("hashtags"),
            }
            try:
                validated = self._validate_article(candidate, facts, source_title)
            except (AIError, ValueError) as exc:
                log.warning("Relecture arabe passe %d/%d invalide (correction ignorée) : %s", pass_no, passes, exc)
                continue
            valid_article = validated
            changes = corrected.get("changes") or []
            total_changes += len(changes)
            issues = [str(item) for item in remaining if str(item).strip()][:5]
            log.info(
                "Relecture arabe passe %d/%d : %d changement(s), %d erreur(s) restante(s)",
                pass_no,
                passes,
                len(changes),
                len(issues),
            )
        if total_changes:
            log.info("Relecture arabe : %d correction(s) appliquée(s)", total_changes)
        repaired_lines, spacing_changes = _repair_title_word_spacing(
            list(valid_article.get("title_lines") or []),
            str(valid_article.get("body") or ""),
        )
        if spacing_changes:
            log.info(
                "Espacement du titre corrigé (%d) : %s",
                len(spacing_changes),
                " | ".join(spacing_changes),
            )
            candidate = dict(valid_article)
            candidate["title_lines"] = repaired_lines
            try:
                valid_article = self._validate_article(candidate, facts, source_title)
            except (AIError, ValueError) as exc:
                log.warning("Espacement du titre corrigé invalide : %s", exc)
                issues = (issues + [f"espacement du titre corrigé invalide : {exc}"])[:5]
        return valid_article, issues

    def back_translate_title(self, title_lines: list[str]) -> str:
        arabic = " ".join(str(line).strip() for line in title_lines if str(line).strip())
        raw = self._generate_text(TITLE_BACK_SYSTEM, arabic, json_mode=False, temperature=0.0)
        cleaned = " ".join(str(raw or "").split()).strip(' "\'«»“”')
        if not cleaned:
            raise AIError("retraduction du titre vide")
        return cleaned

    def audit_article(
        self,
        facts: dict,
        article: dict,
        source_title: str = "",
        back_title: str = "",
    ) -> tuple[bool, list[str], list[str], list[str], list[str]]:
        facts_payload = {
            key: facts.get(key)
            for key in ("topic", "story_hook", "engagement_angle", "facts", "key_numbers", "context")
        }
        article_payload = {
            key: article.get(key)
            for key in ("title_lines", "body")
        }
        prompt = (
            "TITRE SOURCE officiel (français) :\n"
            + str(source_title or "")
            + "\n\nTRADUCTION INVERSE DU TITRE ARABE (retraduction française, indicative) :\n"
            + str(back_title or "")
            + "\n\nFiche factuelle :\n"
            + json.dumps(facts_payload, ensure_ascii=False, indent=2)
            + "\n\nArticle arabe à vérifier :\n"
            + json.dumps(article_payload, ensure_ascii=False, indent=2)
        )
        raw = self._generate_text(AUDIT_SYSTEM, prompt, temperature=0.0)
        data = _parse_json(raw)

        def _items(value: Any) -> list[str]:
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list):
                return []
            return [str(item).strip() for item in value if str(item).strip()][:5]

        return (
            bool(data.get("supported", False)),
            _items(data.get("unsupported_claims")),
            _items(data.get("arabic_errors")),
            _items(data.get("title_errors")),
            _items(data.get("editorial_errors")),
        )

    def write_article(self, facts: dict, source_title: str = "") -> dict:
        facts_json = json.dumps(facts, ensure_ascii=False, indent=2)
        prompt = (
            "TITRE SOURCE officiel (français — base du titre-résumé arabe, à enrichir uniquement avec les faits vérifiés de la fiche) :\n"
            + (str(source_title or facts.get("topic") or "").strip())
            + "\n\nFiche factuelle (JSON) :\n"
            + facts_json
        )
        errors: list[str] = []
        feedback = ""
        for attempt in range(1, 6):
            attempt_prompt = prompt
            if feedback:
                attempt_prompt += (
                    "\n\nIMPORTANT — la tentative précédente a été refusée pour ce motif : "
                    + feedback
                    + "\nCorrige-le et réponds exactement au format demandé (LIGNE1, LIGNE2, LIGNE3, LIGNE4, LIGNE5, HASHTAGS, CORPS, FIN), sans JSON ni markdown."
                )
            try:
                raw = self._generate_text(ARTICLE_SYSTEM, attempt_prompt, json_mode=False, temperature=0.85)
            except AIError as exc:
                feedback = f"appel IA impossible : {exc}"
                errors.append(feedback)
                log.warning("Appel IA impossible (essai %d/5) : %s", attempt, exc)
                continue

            try:
                data = _parse_article_output(raw)
                article = self._validate_article(data, facts, source_title)
            except (AIError, ValueError, json.JSONDecodeError) as exc:
                feedback = str(exc)
                errors.append(feedback)
                log.warning("Article arabe invalide (essai %d/5) : %s", attempt, exc)
                continue

            article, proof_issues = self._proofread_and_validate(article, facts, source_title)
            if proof_issues:
                feedback = "relecture arabe — erreurs restantes : " + " ; ".join(proof_issues)
                errors.append(feedback)
                log.warning("Relecture arabe non satisfaisante (essai %d/5) : %s", attempt, feedback)
                continue

            try:
                back_title = self.back_translate_title(article["title_lines"])
            except Exception as exc:  # noqa: BLE001
                feedback = f"retraduction du titre impossible : {exc}"
                errors.append(feedback)
                log.warning("Retraduction du titre impossible (essai %d/5) : %s", attempt, exc)
                continue

            facts_text_for_title = json.dumps(
                {
                    "topic": facts.get("topic", ""),
                    "story_hook": facts.get("story_hook", ""),
                    "engagement_angle": facts.get("engagement_angle", ""),
                    "facts": facts.get("facts", []),
                    "key_numbers": facts.get("key_numbers", []),
                    "context": facts.get("context", ""),
                },
                ensure_ascii=False,
            )
            source_numbers = _numbers(source_title) | (_word_numbers(source_title) - {"1"})
            facts_numbers = _numbers(facts_text_for_title) | (_word_numbers(facts_text_for_title) - {"1"})
            supported_numbers = source_numbers | facts_numbers
            back_numbers = _numbers(back_title) | (_word_numbers(back_title) - {"1"})

            structural_title_errors: list[str] = []
            extra_numbers = sorted(back_numbers - supported_numbers)
            if extra_numbers:
                structural_title_errors.append(
                    "chiffres ajoutés au titre, absents du titre source et de la fiche : " + ", ".join(extra_numbers)
                )
            missing_numbers = sorted(source_numbers - back_numbers)
            if missing_numbers:
                structural_title_errors.append(
                    "chiffres du titre source absents de la retraduction : " + ", ".join(missing_numbers)
                )
            demonym_re = re.compile(r"\b(fran[cç]ais(?:e|s|es)?|french)\b", re.IGNORECASE)
            support_text = str(source_title or "") + "\n" + facts_text_for_title
            if demonym_re.search(back_title) and not demonym_re.search(support_text):
                structural_title_errors.append(
                    "nationalité ajoutée au titre, absente du titre source et de la fiche"
                )
            story_hook = str(facts.get("story_hook") or "").strip()
            if _title_missing_story_hook(article["title_lines"], story_hook):
                structural_title_errors.append(
                    "story_hook de la fiche absent du titre (le titre doit commencer par le hook concret)"
                )

            try:
                supported, claims, lang_errors, title_errors, editorial_errors = self.audit_article(
                    facts, article, source_title, back_title
                )
            except Exception as exc:  # noqa: BLE001 - sans audit, on ne publie pas
                feedback = f"audit impossible : {exc}"
                errors.append(feedback)
                log.warning("Audit éditorial impossible (essai %d/5) : %s", attempt, exc)
                continue

            title_errors = title_errors + structural_title_errors

            if supported and not lang_errors and not title_errors and not editorial_errors:
                article["palette"] = self._normalize_palette(facts.get("palette"))
                log.info(
                    "Audit éditorial : article soutenu par la fiche, titre représentatif soutenu, règles éditoriales et arabe corrects"
                )
                return article

            problems: list[str] = []
            if not supported:
                problems.append(
                    "passages non soutenus par la fiche : "
                    + (" ; ".join(claims) or "affirmation non soutenue")
                )
            if title_errors:
                problems.append("titre non soutenu par le titre source et la fiche : " + " ; ".join(title_errors))
            if editorial_errors:
                problems.append("règles éditoriales non respectées : " + " ; ".join(editorial_errors))
            if lang_errors:
                problems.append("fautes d'orthographe ou de grammaire arabes : " + " ; ".join(lang_errors))
            reason = " | ".join(problems)
            feedback = (
                "Audit éditorial — "
                + reason
                + ". Corrige ces points sans rien inventer (titre-résumé arabe représentatif construit à partir du titre source ET de la fiche : style accrocheur et adjectif émotionnel autorisés si les faits les soutiennent, aucune information inventée ni info clé du titre source omise ; corps fondé sur la fiche, style journalistique clair, présomption d'innocence, protection des mineurs, pas de sensationnalisme ni ragebait, 0 à 4 emojis dans le corps seulement, question finale spécifique et liée à un enjeu concret terminée par ؟ — jamais « ما رأيكم؟ » ni « ما رأيك في هذا الموضوع؟ » —, 3 à 5 hashtags 100 % arabes), puis renvoie tout le format complet (LIGNE1..LIGNE5, HASHTAGS, CORPS, FIN)."
            )
            errors.append("audit : " + reason)
            log.warning("Audit éditorial refusé (essai %d/5) : %s", attempt, reason)

        raise AIError("Article arabe non validé après 5 essais : " + " | ".join(errors[-3:]))

    def check_photo_relevance(
        self,
        image_bytes: bytes,
        facts: dict,
        source_title: str = "",
        mime_type: str = "image/jpeg",
    ) -> dict:
        """Vérifie par Gemini Vision que la photo illustre directement l'article."""
        lines: list[str] = []
        if source_title:
            lines.append("Titre source : " + str(source_title).strip())
        if facts.get("topic"):
            lines.append("Sujet : " + str(facts.get("topic")).strip())
        raw_facts = facts.get("facts") or []
        if isinstance(raw_facts, str):
            raw_facts = [raw_facts]
        fact_lines = [str(item).strip() for item in raw_facts if str(item).strip()][:6]
        if fact_lines:
            lines.append("Faits clés : " + " | ".join(fact_lines))
        key_numbers = facts.get("key_numbers") or []
        if isinstance(key_numbers, str):
            key_numbers = [key_numbers]
        number_line = ", ".join(str(item).strip() for item in key_numbers if str(item).strip())
        if number_line:
            lines.append("Chiffres clés : " + number_line[:300])
        if facts.get("context"):
            lines.append("Contexte : " + str(facts.get("context")).strip())
        context = "\n".join(lines)[:1800]
        prompt = PHOTO_RELEVANCE_PROMPT.replace("{context}", context)
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
        last_error: Exception | None = None
        for model in self.text_models:
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=[part, prompt],
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=512,
                        response_mime_type="application/json",
                    ),
                )
                text = (getattr(response, "text", None) or "").strip()
                if not text:
                    continue
                data = _parse_json(text)
                if not isinstance(data, dict):
                    continue
                raw_relevant = data.get("relevant")
                if isinstance(raw_relevant, bool):
                    relevant = raw_relevant
                elif isinstance(raw_relevant, (int, float)):
                    relevant = bool(raw_relevant)
                else:
                    relevant = str(raw_relevant or "").strip().lower() in ("true", "vrai", "oui", "yes", "1")
                try:
                    score = float(data.get("score", 0))
                except (TypeError, ValueError):
                    score = 0.0
                score = max(0.0, min(100.0, score))
                return {
                    "relevant": relevant,
                    "score": int(round(score)),
                    "subject": " ".join(str(data.get("subject") or "").split())[:160],
                    "reason": " ".join(str(data.get("reason") or "").split())[:240],
                }
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                log.warning("Échec Gemini Vision pertinence photo (%s) : %s", model, exc)
        raise AIError(f"pertinence photo impossible : {last_error}" if last_error else "pertinence photo impossible")

    def describe_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
        for model in self.text_models:
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=[part, VISION_PROMPT],
                    config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=2048),
                )
                text = (getattr(response, "text", None) or "").strip()
                if text:
                    return text
            except Exception as exc:  # noqa: BLE001
                log.warning("Échec Gemini Vision (%s) : %s", model, exc)
        return ""

    def background_report(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        subject: str = "",
        elements: list[str] | None = None,
    ) -> dict:
        """Évalue un fond généré : texte/logo, qualité visuelle, fidélité, composition."""
        neutral = {
            "contains_text_or_logo": False,
            "visual_quality": 6,
            "subject_match": 6,
            "composition": 6,
            "notes": "QA indisponible",
        }
        part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
        prompt = (
            BG_QA_PROMPT.replace("{subject}", _squash(subject) or "actualité générale")
            .replace(
                "{elements}",
                "; ".join(str(item) for item in (elements or [])) or "aucun élément précis",
            )
        )
        for model in self.text_models:
            try:
                response = self.client.models.generate_content(
                    model=model,
                    contents=[part, prompt],
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=512,
                        response_mime_type="application/json",
                    ),
                )
                text = (getattr(response, "text", None) or "").strip()
                if not text:
                    continue
                try:
                    data = _parse_json(text)
                except AIError as exc:
                    log.warning("QA fond illisible (%s) : %s", model, exc)
                    continue
                return {
                    "contains_text_or_logo": bool(data.get("contains_text_or_logo", False)),
                    "visual_quality": _score(data.get("visual_quality")),
                    "subject_match": _score(data.get("subject_match")),
                    "composition": _score(data.get("composition")),
                    "notes": _squash(data.get("notes"))[:200],
                }
            except Exception as exc:  # noqa: BLE001
                log.warning("Échec QA fond Gemini (%s) : %s", model, exc)
        log.warning("QA fond indisponible : évaluation neutre")
        return neutral

    def generate_image(self, prompt: str) -> bytes | None:
        errors: list[str] = []
        for model in self.image_models:
            try:
                response = self.client.models.generate_content(model=model, contents=prompt)
                data = _first_image_bytes(response)
                if data:
                    return data
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model} : {exc}")
                log.warning("Échec Gemini Image (%s) : %s", model, exc)
                continue

            try:
                config_kwargs: dict[str, Any] = {"response_modalities": ["IMAGE"]}
                if hasattr(types, "ImageConfig"):
                    try:
                        config_kwargs["image_config"] = types.ImageConfig(aspect_ratio="4:5")
                    except Exception:  # noqa: BLE001
                        pass
                response = self.client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                data = _first_image_bytes(response)
                if data:
                    return data
                errors.append(f"{model} : aucune image dans la réponse")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{model} (config image) : {exc}")
                log.warning("Échec Gemini Image config (%s) : %s", model, exc)
        if errors:
            log.warning("Génération d'image Gemini impossible : %s", " | ".join(errors))
        return None
