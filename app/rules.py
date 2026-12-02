"""Regole deterministiche pre-LLM per classificazione rapida e tagging."""

from pathlib import Path

# Mappatura (pattern nel percorso/nome file -> (categoria, tags))
PATH_RULES: list[tuple[tuple[str, ...], str, list[str]]] = [
    (("alimenti", "mantenimento"), "Alimenti", ["alimenti"]),
    (("garanzia", "garanzie", "warranty"), "Garanzie", ["garanzia"]),
    (("bolletta", "bollette", "enel", "eni", "hera", "a2a", "iren", "acqua", "luce", "gas", "fibra", "tim", "vodafone", "fastweb", "wind"), "Utenze e Bollette", ["bolletta"]),
    (("f24", "730", "unico", "agenzia_entrate", "agenzia delle entrate", "imu", "tari", "tasi", "irpef", "cu_", "certificazione_unica"), "Fisco e Tasse", ["fisco"]),
    (("busta_paga", "bustapaga", "cedolino", "inps", "pension", "cud"), "Lavoro e Previdenza", ["lavoro"]),
    (("carta_identita", "carta d'identita", "passaporto", "patente", "tessera_sanitaria", "codice_fiscale"), "Documenti di identità", ["identità"]),
    (("assicuraz", "polizza", "rca", "rc_auto", "unipol", "allianz", "generali", "axa"), "Assicurazioni", ["assicurazione"]),
    (("multa", "verbale", "bollo_auto", "tagliando", "revisione_auto", "telepass"), "Auto e Multe", ["auto"]),
    (("condomini", "amministratore", "millesimi", "assemblea"), "Condominio", ["condominio"]),
    (("referto", "analisi", "ricetta_medica", "visita_medica", "ospedale", "ausl", "asl", "ticket_sanitario", "farmacia"), "Salute e Sanità", ["salute"]),
    (("estratto_conto", "bonifico", "mutuo", "iban", "banca", "carta_credito", "fineco", "intesa", "unicredit"), "Banca e Finanza", ["banca"]),
    (("scontrino", "ricevuta_fiscale"), "Scontrini", ["scontrino"]),
    (("contratto", "locazione", "affitto", "rogito", "atto_notarile", "delega"), "Contratti e Legale", ["contratto"]),
    (("manuale", "istruzioni", "datasheet", "guida"), "Manuali e Documentazione", ["manuale"]),
    (("ricetta", "ricette", "cucina"), "Ricette", ["ricetta"]),
]


def apply_deterministic_rules(rel_path: str | Path) -> tuple[str | None, list[str]]:
    """Applica regole deterministiche su percorso e nome file.

    Restituisce (categoria_suggerita, lista_tag).
    """
    normalized = str(rel_path).lower().replace("-", "_")
    matched_category: str | None = None
    matched_tags: list[str] = []

    for keywords, category, tags in PATH_RULES:
        if any(kw in normalized for kw in keywords):
            if matched_category is None:
                matched_category = category
            for t in tags:
                if t not in matched_tags:
                    matched_tags.append(t)

    return matched_category, matched_tags
