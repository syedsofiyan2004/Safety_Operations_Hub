"""Multilingual cue lists for local, explainable extraction and duplicate matching (de/fr/it/en/es).

Event terms map reported wording to a coarse concept key used only for local matching. They are not
MedDRA codes and carry no clinical assessment.
"""

LEXICON_VERSION = "lexicon-v3"

EVENT_CONCEPTS: dict[str, list[str]] = {
    "rash": ["hautausschlag", "ausschlag", "éruption cutanée", "eruption cutanee", "éruption", "eruzione cutanea",
             "eruzione", "erupción cutánea", "erupcion cutanea", "erupción", "sarpullido", "exanthem", "rash"],
    "nausea": ["übelkeit", "uebelkeit", "nausées", "nausees", "nausée", "nausee", "nausea", "náuseas", "nauseas",
               "náusea"],
    "dizziness": ["schwindel", "vertige", "vertiges", "vertigini", "capogiro", "mareo", "mareos", "dizziness", "dizzy"],
    "headache": ["kopfschmerz", "kopfschmerzen", "céphalée", "cephalee", "mal de tête", "maux de tête", "mal di testa",
                 "cefalea", "dolor de cabeza", "headache"],
    "hospitalisation": ["hospitalisation", "hospitalization", "hospitalisiert", "krankenhaus", "ricovero",
                        "ricoverato", "ricoverata", "hospitalización", "hospitalizacion", "hospitalizado", "hospitalised",
                        "hospitalized", "hospitalisé", "hospitalisée"],
    "vomiting": ["erbrechen", "vomissement", "vomissements", "vomito", "vómito", "vómitos", "vomiting"],
    "fatigue": ["müdigkeit", "fatigue", "stanchezza", "cansancio", "fatiga", "tiredness"],
    "pruritus": ["juckreiz", "démangeaisons", "demangeaisons", "démangeaison", "demangeaison", "prurit", "prurito",
                 "picazón", "picazon", "picor", "itching", "itch"],
    "swelling": ["schwellung", "gonflement", "gonfiore", "hinchazón", "hinchazon", "swelling"],
    "fever": ["fieber", "fièvre", "fievre", "febbre", "fiebre", "fever"],
    "injection_site_reaction": ["reaktion an der injektionsstelle", "réaction au site d'injection",
                                "reazione nel sito di iniezione", "reacción en el lugar de inyección",
                                "injection site reaction"],
}

# Local matching vocabulary, not regulatory coding or a clinical diagnosis.
EVENT_CONCEPTS.update({
    "palpitations": ["palpitations", "heart racing", "racing heartbeat", "Herzrasen", "Herzklopfen", "palpitazioni", "palpitaciones"],
    "insomnia": ["insomnia", "sleeplessness", "inability to sleep", "Schlaflosigkeit", "insomnie", "insonnia", "insomnio"],
    "hair_loss": ["hair loss", "loss of hair", "Haarausfall", "chute de cheveux", "perte de cheveux", "perdita di capelli", "caída del cabello"],
    "tinnitus": ["tinnitus", "ringing in the ears", "ringing ears", "Ohrgeräusche", "Ohrensausen", "acouphènes", "ronzio alle orecchie", "zumbido en los oídos", "zumbido de oídos"],
    "joint_pain": ["joint pain", "aching joints", "painful joints", "Gelenkschmerzen", "douleurs articulaires", "dolori articolari", "dolor articular", "dolores articulares"],
    "blurred_vision": ["blurred vision", "blurry vision", "verschwommenes Sehen", "vision floue", "vista offuscata", "visione offuscata", "visión borrosa"],
})

QUALIFIED_REPORTERS = ["community pharmacist", "treating GP", "practice nurse", "pharmacist", "nurse", "physician", "doctor",
    "Apothekerin", "Apotheker", "Hausärztin", "Hausarzt", "Pflegefachmann", "Pflegefachfrau",
    "pharmacien d'officine", "pharmacien", "pharmacienne", "médecin traitant", "médecin", "infirmière", "infirmier",
    "farmacista", "medico curante", "infermiera", "infermiere", "farmacéutica", "farmacéutico", "médico de cabecera", "enfermero", "enfermera"]
NON_CLINICAL_STATEMENTS = ["no clinical information is given", "keine klinischen Angaben", "aucune information clinique",
    "nessuna informazione clinica", "sin información clínica"]

GENERIC_REACTION = ["reaktion", "réaction", "reaction", "reazione", "reacción", "reaccion", "nebenwirkung",
                    "effet indésirable", "effetto collaterale", "efecto secundario", "side effect", "felt unwell",
                    "malessere", "malestar", "unwohl", "pas bien"]

# Verbs/phrases that typically introduce a reported clinical complaint. When no lexicon event and no
# explicit no-event cue match, these route the item to uncertain rather than no_signal_review.
CLINICAL_EXPERIENCE_CUES = [
    "experienced", "developed", "presented with", "felt unwell",
    "a présenté", "a presente", "a eu", "signale des", "signale une", "signale un",
    "ha avuto", "ha presentato", "riferisce",
    "tuvo", "presentó", "presento", "informa de",
    "bekam", "aufgetreten", "entwickelt", "hatte",
]

NO_EVENT_CUES = ["kein unerwünschtes ereignis", "keine nebenwirkung", "aucun effet indésirable",
                 "aucun événement indésirable", "non viene segnalato alcun evento avverso", "nessun evento avverso",
                 "no se notifica ningún evento adverso", "ningún evento adverso", "no adverse event",
                 "no side effect", "without any adverse", "senza eventi avversi"]

PATIENT_WORDS = ["patient", "patientin", "patienten", "paziente", "paciente", "malade", "assistito"]
REPORTER_WORDS = ["reporter", "melder", "melderin", "déclarant", "declarant", "déclarante", "segnalatore",
                  "segnalatrice", "notificador", "informante", "autor del informe", "caller", "anrufer",
                  "appelant", "chiamante", "llamante", "autore della segnalazione"]
PRODUCT_WORDS = ["product", "produkt", "produit", "prodotto", "producto", "medication", "medikament",
                 "médicament", "farmaco", "medicamento", "drug", "arzneimittel"]

NEGATION_CUES = ["sin ", "without", "ohne", "sans ", "senza", "not ", "nicht", "no ", "non ", "kein", "aucun",
                 "ningún", "nessun", "weder", "ni "]
UNCLEAR_CUES = ["nicht eindeutig", "unklar", "unclear", "not clear", "uncertain", "pas clair", "incertain",
                "non chiaro", "incerto", "no está claro", "no esta claro", "dudoso", "possibly", "möglicherweise",
                "peut-être", "forse", "quizás", "quizas", "posiblemente"]
UNKNOWN_CUES = ["not yet known", "unknown", "unbekannt", "noch nicht bekannt", "inconnu", "pas encore connu",
                "sconosciuto", "non ancora noto", "desconocido", "aún no se conoce", "not known", "not stated",
                "sin indicar", "nicht genannt", "non précisé", "non indicato", "no indicado"]

MONTHS = {
    "januar": 1, "january": 1, "janvier": 1, "gennaio": 1, "enero": 1,
    "februar": 2, "february": 2, "février": 2, "fevrier": 2, "febbraio": 2, "febrero": 2,
    "märz": 3, "maerz": 3, "march": 3, "mars": 3, "marzo": 3,
    "april": 4, "avril": 4, "aprile": 4, "abril": 4,
    "mai": 5, "may": 5, "maggio": 5, "mayo": 5,
    "juni": 6, "june": 6, "juin": 6, "giugno": 6, "junio": 6,
    "juli": 7, "july": 7, "juillet": 7, "luglio": 7, "julio": 7,
    "august": 8, "août": 8, "aout": 8, "agosto": 8,
    "september": 9, "septembre": 9, "settembre": 9, "septiembre": 9, "setiembre": 9,
    "oktober": 10, "october": 10, "octobre": 10, "ottobre": 10, "octubre": 10,
    "november": 11, "novembre": 11, "noviembre": 11,
    "dezember": 12, "december": 12, "décembre": 12, "decembre": 12, "dicembre": 12, "diciembre": 12,
}


def concept_for(term: str) -> str | None:
    from .terminology import fold
    t = fold(term)
    for concept, words in EVENT_CONCEPTS.items():
        if t == concept or t in {fold(word) for word in words}:
            return concept
    return None
