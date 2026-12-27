"""Safety rules as plain functions. No LLM and no database, so they are easy to test."""
import re
from dataclasses import dataclass, field

ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")
DIETS = ("veg", "jain", "eggetarian", "nonveg")

ALLERGEN_WORDS = {
    "dairy": ["dairy"], "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"],
    "egg": ["egg"], "eggs": ["egg"],
    "gluten": ["gluten"], "wheat": ["gluten"],
    "peanut": ["peanut"], "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"],
    "shellfish": ["shellfish"], "prawn": ["shellfish"], "prawns": ["shellfish"],
    "shrimp": ["shellfish"], "crab": ["shellfish"],
    "soy": ["soy"], "soya": ["soy"],
    "tree_nut": ["tree_nut"], "tree_nuts": ["tree_nut"], "cashew": ["tree_nut"],
    "cashews": ["tree_nut"], "almond": ["tree_nut"], "almonds": ["tree_nut"],
    "doodh": ["dairy"], "anda": ["egg"], "ande": ["egg"], "moongfali": ["peanut"], "mungfali": ["peanut"],
    "moongphali": ["peanut"], "mungphali": ["peanut"], "jhinga": ["shellfish"],
    # Plain "nuts" is ambiguous, so the safe reading covers both groups.
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
}
DIET_WORDS = {
    "veg": "veg", "vegetarian": "veg", "jain": "jain",
    "egg": "eggetarian", "eggetarian": "eggetarian", "eggitarian": "eggetarian",
    "nonveg": "nonveg", "non_veg": "nonveg", "non_vegetarian": "nonveg",
}


def _key(value: str) -> str:
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def normalise_allergens(values: list[str]) -> list[str]:
    """Map user words to dataset allergens. Unknown words fail loudly: we cannot protect against them."""
    found: set[str] = set()
    for value in values:
        if _key(value) not in ALLERGEN_WORDS:
            raise ValueError(f"Unknown allergen '{value}'. Supported: {', '.join(ALLERGENS)}")
        found.update(ALLERGEN_WORDS[_key(value)])
    return sorted(found)


def normalise_diet(value: str) -> str:
    if _key(value) not in DIET_WORDS:
        raise ValueError(f"Unknown diet '{value}'. Supported: {', '.join(DIETS)}")
    return DIET_WORDS[_key(value)]


@dataclass
class Rules:
    """What a dish must satisfy. Diets are a list because a request can only add to the profile."""
    diets: list[str]
    allergens: list[str] = field(default_factory=list)


def breaks_diet(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "jain":
        return veg_type != "veg" or not jain_friendly
    if diet == "veg":
        return veg_type != "veg"
    if diet == "eggetarian":
        return veg_type == "nonveg"
    return False


def blocked_reasons(dish, rules: Rules) -> list[str]:
    """Every reason this dish is unsafe. An empty list means it is allowed."""
    reasons = [f"contains {a}" for a in dish.allergens if a in rules.allergens]
    reasons += [f"not {d}" for d in rules.diets if breaks_diet(d, dish.veg_type, dish.jain_friendly)]
    return reasons


# ---- Reading limits out of the user's own chat message ----

_WORDS = "|".join(sorted((w.replace("_", "[ -]") for w in ALLERGEN_WORDS), key=len, reverse=True))
_ALLERGEN_PATTERNS = [
    re.compile(rf"\b(?:no|without|avoid|allergic to|allergy to|allergies to)\s+(?:any\s+)?"
               rf"((?:{_WORDS})(?:\s*(?:,|and|or|&)\s*(?:{_WORDS}))*)\b", re.I),
    re.compile(rf"\b({_WORDS})[ -](?:free|allergy)\b", re.I),
    re.compile(rf"\b({_WORDS})\s+(?:nahi|nahin|mat|ke bina|ke bagair|se allergy|ki allergy)\b", re.I),
]
_BUDGET = re.compile(r"\b(?:under|below|within|less than|up ?to|max(?:imum)?|at most)\s*"
                     r"(?:₹|rs\.?|inr)?\s*(\d{2,6})\b(?!\s*(?:min|km|hour|hr))(?!\s*(?:each|per))", re.I)
_HINDI_LIMIT = r"\s*(?:ke\s+(?:and\w+r|under|neeche|niche|bhitar)|se\s+kam|tak)\b"
_HINDI_BUDGET = re.compile(rf"\b(\d{{2,6}})\s*(?:₹|rs\.?|rupees?|rupa\w+)?{_HINDI_LIMIT}", re.I)
_HINDI_ETA = re.compile(rf"\b(\d{{1,3}})\s*min\w*{_HINDI_LIMIT}", re.I)
_ETA = re.compile(r"\b(?:in|within|under|below|less than|max(?:imum)?|at most)\s*(\d{1,3})\s*min", re.I)
_YES = re.compile(r"\b(yes|yeah|yea|ya|yah|yeps?|yups?|sure|ok|okay|okie|confirm|confirmed|done|go ahead|go for it|place (?:it|the order|order)"
                  r"|proceed|do it|order it|haan|han|haa|ha|ji|theek|thik|bilkul|kar do|kardo)\b|^\s*y\s*$", re.I)
_NOT_YES = re.compile(r"\b(no|not|don'?t|nahi|nahin|mat|but|instead|wait|change|swap|replace|cancel|remove"
                      r"|add|make it|less|more|another|if|unless|except|without|later|never|stop|hold on|ruko|lekin)\b|\?", re.I)


_ENGLISH = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
_NUMBERS = {w: i for i, w in enumerate(_ENGLISH.split(), 1)} | {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "pandrah": 15, "bees": 20, "pachees": 25, "tees": 30, "chalis": 40, "chaalis": 40,
    "pachas": 50, "pachaas": 50, "saath": 60, "dedh": 1.5, "dhai": 2.5, "dhaai": 2.5}
_SCALES = {"hundred": 100, "sau": 100, "thousand": 1000, "hazaar": 1000, "hazar": 1000}
_NUMBER_RUN = re.compile(rf"\b(?:(?:{'|'.join([*_NUMBERS, *_SCALES])}|and)\b[\s-]*)+", re.I)


def words_to_digits(text: str) -> str:
    """Speech arrives as words: 'three hundred and fifty' and 'dedh sau' become 350 and 150."""
    def convert(match: re.Match) -> str:
        words = [w for w in re.split(r"[\s-]+", match[0].lower()) if w and w != "and"]
        if not words:
            return match[0]
        total, part = 0, 0
        for word in words:
            if word in _SCALES:
                part = (part or 1) * _SCALES[word]
                if _SCALES[word] == 1000:
                    total, part = total + part, 0
            else:
                part += _NUMBERS[word]
        return f"{int(total + part)} "
    return _NUMBER_RUN.sub(convert, text)


def limits_from_text(text: str) -> dict:
    """Allergens, diet, budget and delivery time the user stated in this message."""
    text = words_to_digits(text)
    allergens: set[str] = set()
    for pattern in _ALLERGEN_PATTERNS:
        for match in pattern.findall(text):
            for word in re.findall(_WORDS, match, re.I):
                allergens.update(ALLERGEN_WORDS[_key(word)])
    diet = None
    if re.search(r"\bjain\b", text, re.I):
        diet = "jain"
    elif re.search(r"(?<!non )(?<!non-)\bvegetarian\b|\bpure veg\b|\b(?:i am|i'm|im) veg\b", text, re.I):
        diet = "veg"
    budget = _BUDGET.search(text) or _HINDI_BUDGET.search(text)
    eta = _ETA.search(text) or _HINDI_ETA.search(text)
    return {"allergens": sorted(allergens), "diet": diet, "max_total": int(budget[1]) if budget else None,
            "max_eta_minutes": int(eta[1]) if eta else None}


def is_clear_yes(text: str) -> bool:
    """True only for a plain yes. 'Yes but make it two' is an edit, not a yes."""
    texts = (text, re.sub(r"([a-z])\1+", r"\1", text, flags=re.I))  # also read "yesss" as "yes" and "nooo" as "no"
    yes = any(_YES.search(t) for t in texts) or re.search("हाँ|हां|ठीक है|जी", text)
    return bool(yes) and not any(_NOT_YES.search(t) for t in texts) and not re.search("नहीं|नही|मत|लेकिन|बदल", text)
