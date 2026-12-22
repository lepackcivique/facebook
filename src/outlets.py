OUTLET_BRANDS = (
    "France 24",
    "20 Minutes",
    "Le Figaro",
    "Franceinfo",
    "RFI",
    "BFMTV",
    "CNews",
    "Europe 1",
    "Le Monde",
    "L'Express",
    "La Dépêche",
    "Jeune Afrique",
    "Bladi.net",
    "Yabiladi",
    "Hespress FR",
    "TelQuel",
    "TSA Algérie",
    "ObservAlgérie",
    "Kapitalis",
    "Webdo",
    "La Cimade",
    "GISTI",
    "Vie-publique",
    "Service-Public",
    "SaphirNews",
    "Oumma",
)


def outlet_label(source: str) -> str:
    text = " ".join(str(source or "").split())
    lowered = text.lower()
    for brand in OUTLET_BRANDS:
        if lowered.startswith(brand.lower()):
            return brand
    return text or "Source"
