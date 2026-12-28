"""Transaction types, categories, family purposes and built-in merchant keyword rules."""

from __future__ import annotations

import re
from collections.abc import Iterable

# What a transaction does to your books (independent of spending category).
TXN_TYPES = {
    "expense": "Expense",
    "income": "Income",
    "transfer_own": "Transfer between your accounts",
    "family": "Family transfer",
    "loan": "Loan to / from someone",
    "investment": "Investment",
    "cash_withdrawal": "Cash withdrawal",
    "loan_repayment": "Loan repayment",
    "refund": "Refund / reversal",
    "failed": "Failed (no money moved)",
    "unclassified": "Needs classification",
}

EXPENSE_CATEGORIES = [
    "Groceries",
    "Food & dining",
    "Online shopping",
    "Shopping",
    "Utilities",
    "Mobile & internet",
    "Healthcare",
    "Subscriptions & software",
    "Entertainment",
    "Travel & transport",
    "Fuel",
    "Education",
    "Rent & housing",
    "Insurance",
    "Personal care",
    "Gifts & donations",
    "Family support",
    "Bank charges",
    "Payments to people",
    "Uncategorized",
]

# Broad spending groups for the big picture. Each category belongs to one group; categories the
# user invents fall under "Other". Order is the display order of the legend.
SPEND_GROUPS: list[tuple[str, list[str]]] = [
    ("Food & groceries", ["Food & dining", "Groceries"]),
    ("E-commerce", ["Online shopping"]),
    ("Shops & stores", ["Shopping"]),
    ("Petrol & travel", ["Fuel", "Travel & transport"]),
    ("Bills & recharges", ["Mobile & internet", "Utilities", "Rent & housing", "Insurance"]),
    ("Subscriptions & fun", ["Subscriptions & software", "Entertainment"]),
    ("Health & care", ["Healthcare", "Personal care"]),
    ("Education", ["Education"]),
    ("People & giving", ["Payments to people", "Family support", "Gifts & donations"]),
    ("Other", ["Bank charges", "Uncategorized"]),
]
_GROUP_OF = {c: g for g, cats in SPEND_GROUPS for c in cats}


def spend_group(category: str | None) -> str:
    return _GROUP_OF.get(category or "Uncategorized", "Other")


# Brands that appear under several spellings ("PAY*Flipkart Internet", "ekart", ...), so a
# merchant's spending adds up in one place. Anything else keeps its own (tidied) name.
_BRANDS: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in [
        ("AWS", r"\baws\b|amazon web"),
        ("Amazon", r"amazon"),
        ("Flipkart", r"flipkart|ekart|shopsy"),
        ("Meesho", r"meesho|fashnear"),
        ("Myntra", r"myntra"),
        ("Microsoft", r"microsoft|microsbus|micros\b"),
        ("Anthropic (Claude)", r"anthropic|claude"),
        ("Google", r"google"),
        ("Jio", r"\bjio\b"),
        ("Airtel", r"airtel"),
        ("Swiggy", r"swiggy"),
        ("Zomato", r"zomato"),
        ("PlayStation", r"playstation"),
        ("Netflix", r"netflix"),
        ("Spotify", r"spotify"),
        ("Uber", r"\buber\b"),
    ]
]


def merchant_name(counterparty: str | None) -> str:
    if not counterparty or not counterparty.strip():
        return "Unknown"
    for name, pattern in _BRANDS:
        if pattern.search(counterparty):
            return name
    text = " ".join(counterparty.split())
    return text.title() if text.isupper() or text.islower() else text


INCOME_CATEGORIES = [
    "Salary",
    "Freelance income",
    "Interest",
    "Cashback & rewards",
    "Received from people",
    "Gifts received",
    "Other income",
]

INVESTMENT_CATEGORIES = [
    "Mutual funds / SIP",
    "Fixed & recurring deposits",
    "Stocks",
    "Other investments",
]

FAMILY_PURPOSES = {
    "savings_contribution": "Savings kept with them for you",
    "savings_withdrawal": "Taking back your savings",
    "loan_given": "Loan you gave",
    "loan_repayment_received": "Repayment of a loan you gave",
    "borrowed": "Money you borrowed",
    "loan_repaid": "Repaying money you borrowed",
    "household_contribution": "Household expenses",
    "gift_given": "Gift / support you gave",
    "gift_received": "Gift you received",
    "unclassified": "Not classified yet",
}
# Purposes that apply to a "loan" transaction with a friend or any other contact.
LOAN_PURPOSES = {
    "loan_given": "Temporary loan you gave",
    "loan_repayment_received": "They paid back your loan",
    "borrowed": "Money you borrowed",
    "loan_repaid": "You paid back money you borrowed",
    "unclassified": "Not classified yet",
}
# Every value the API accepts for Txn.category / Txn.purpose (anything else is in no report).
ALL_CATEGORIES = frozenset(EXPENSE_CATEGORIES + INCOME_CATEGORIES + INVESTMENT_CATEGORIES)
ALL_PURPOSES = frozenset(FAMILY_PURPOSES) | frozenset(LOAN_PURPOSES)


def check_choice(value: str | None, allowed: Iterable[str], what: str) -> str | None:
    """Pydantic validator body: None passes; anything not in ``allowed`` is rejected."""
    if value is not None and value not in allowed:
        raise ValueError(f"unknown {what}: {value!r}")
    return value


# People in the registry: family members, plus contacts tracked only for loans.
FAMILY_RELATIONSHIPS = ("mother", "father", "spouse", "sibling", "child", "other")
CONTACT_RELATIONSHIP = "friend"

DEBIT_PURPOSES = {
    "savings_contribution",
    "loan_given",
    "loan_repaid",
    "household_contribution",
    "gift_given",
    "unclassified",
}
CREDIT_PURPOSES = {
    "savings_withdrawal",
    "loan_repayment_received",
    "borrowed",
    "gift_received",
    "household_contribution",
    "unclassified",
}

# Ordered: first match wins. Patterns run against the counterparty / merchant text.
_KEYWORDS: list[tuple[str, str]] = [
    (
        "Subscriptions & software",
        r"microsoft|micros\b|microsbus|\baws\b|amazon web|anthropic|claude|openai|"
        r"google|netflix|spotify|youtube|hotstar|jiocinema|prime video|github|notion|adobe|"
        r"apple\.com|icloud|canva|chatgpt|cloudflare|godaddy|hostinger|vercel|digitalocean",
    ),
    ("Entertainment", r"playstation|steam|xbox|bookmyshow|\bpvr\b|inox|gaming|epic games"),
    (
        "Mobile & internet",
        r"\bjio\b|airtel|vodafone|\bvi\b prepaid|bsnl|recharge|broadband|"
        r"fibernet|act fibernet",
    ),
    (
        "Utilities",
        # Card alerts cut merchant names short: "IND*Uttar Pradesh Powe" is the state power board.
        r"uppcl|electricity|electric|power corp|pradesh pow|\bpowe\b|vidyut|bijli|discom|"
        r"\bwater\b|\bgas\b|bescom|tata power|"
        r"\bpiped\b|indane|bharat gas|hp gas",
    ),
    (
        "Food & dining",
        r"zomato|swiggy|restaurant|restorent|resturant|dhaba|\bchai\b|\btea\b|cafe|"
        r"biryani|sweets?\b|sweet hous|bakery|bakers|pizza|burger|\bkfc\b|mcdonald|domino|jalpan|"
        r"\bhotel\b|food|canteen|haldiram|eatery|kitchen|chhole|bhature|\bhandi\b|\bresta\b",
    ),
    (
        "Groceries",
        r"sabji|sabzi|fruit|kirana|grocer|general store|bigbasket|blinkit|zepto|dmart|"
        r"vegetable|dairy|\bmilk\b|supermarket|provision|instamart|bazar|bazaar",
    ),
    (
        "Healthcare",
        r"medic|\bmedi\b|pharma|chemist|hospital|clinic|apollo|netmeds|\b1mg\b|diagnostic|"
        r"dental|pathology|\blab\b",
    ),
    (
        "Online shopping",
        r"flipkart|ekart|shopsy|meesho|fashnear|myntra|amazon|ajio|nykaa|snapdeal|tata ?cliq|"
        r"jiomart|lenskart|firstcry|purplle|mamaearth",
    ),
    (
        "Shopping",
        r"shoes|footwear|decathlon|trends|garment|cloth|fashion|electronics|mobile store|croma|"
        r"stationery|stationary|book ?store|computer",
    ),
    (
        "Travel & transport",
        r"\buber\b|\bola\b|rapido|irctc|redbus|makemytrip|goibibo|indigo|"
        r"air india|railway|\bmetro\b|fastag|parking|\btoll\b|airbnb|\boyo\b|booking\.com|agoda",
    ),
    ("Fuel", r"petrol|fuel|hpcl|bpcl|indian oil|iocl|\bshell\b|filling station"),
    (
        "Education",
        r"school|college|university|coaching|udemy|coursera|byju|unacademy|"
        r"eccouncil|\bexams?\b|examination|tuition",
    ),
    ("Insurance", r"insurance|\blic\b|policybazaar|star health|acko|\bdigit\b"),
    ("Personal care", r"salon|saloon|parlour|parlor|barber|\bspa\b|grooming|hair ?cut"),
    ("Bank charges", r"charges|\bfee\b|gst on|annual fee|penalty"),
]
_COMPILED = [(cat, re.compile(pat, re.IGNORECASE)) for cat, pat in _KEYWORDS]

INVESTMENT_PATTERN = re.compile(
    r"nse clearing|\bbse\b|iccl|indian clearing|mutual fund|\bamc\b|zerodha|groww|kuvera|"
    r"cams|kfin|\bnps\b|ppf|sip\b",
    re.IGNORECASE,
)
LOAN_PATTERN = re.compile(r"\bloan\b|\bemi\b|education loan|loan repay", re.IGNORECASE)
COMPANY_PATTERN = re.compile(
    r"\b(?:pvt|private|ltd|limited|llp|services|technologies|solutions|inc|corp|corporation|"
    r"company|co\b|enterprises|industries|consultancy|software|systems|bank)\b",
    re.IGNORECASE,
)
INTEREST_PATTERN = re.compile(r"\binterest\b|\bint\.? ?(?:pd|paid|cr)\b", re.IGNORECASE)

# Words that mark a payee as a shop or business rather than a private person.
_BUSINESS_WORDS = re.compile(
    r"\b(?:store|stores|mart|market|bazar|bazaar|shop|traders?|trading|agency|agencies|medical|"
    r"medicos?|pharmacy|general|enterprise|enterprises|services?|centre|center|point|hub|"
    r"foods?|sweets?|dairy|hotel|cafe|restaurant|bakery|laundry|studio|salon|mobile|mobiles|"
    r"electronics|electric|hardware|stationery|petrol|pump|garage|travels?|tours?|clinic|"
    r"hospital|lab|school|college|institute|academy|online|digital|pay|payments?|wallet|"
    r"recharge|telecom|energy|power|gas|water|insurance|finance|bank|upi|paytm|phonepe|"
    r"gpay|google|amazon|flipkart|zomato|swiggy|medicines?|chemist|pharma|kirana|fruits?|"
    r"vegetables?|dental|opticals?|jewell?ers?|paan|juice|fashion|garments?|cloth|footwear|"
    r"furniture|motors?|tyres?|xerox|cyber|photo|flowers?|[a-z]*\d[a-z0-9]*)\b",
    re.IGNORECASE,
)


def looks_like_person(name: str | None) -> bool:
    """True when a payee name reads like a private person ("Omkar Deshpande"), not a business.

    A heuristic for labelling only: it moves an unknown payee from "Uncategorized" to
    "Payments to people", which says more, and the user's own answer always wins."""
    if not name:
        return False
    words = name.replace(".", " ").split()
    if not 1 <= len(words) <= 4 or any(len(w) < 2 or not w.isalpha() for w in words):
        return False
    return len(words) >= 2 and not _BUSINESS_WORDS.search(name)


# Payee nicknames people save in UPI apps ("Asha Rao Mother") reveal relationships.
RELATIONSHIP_WORDS = {
    "mother": "mother",
    "mom": "mother",
    "mummy": "mother",
    "maa": "mother",
    "mumma": "mother",
    "father": "father",
    "papa": "father",
    "dad": "father",
    "wife": "spouse",
    "husband": "spouse",
    "brother": "sibling",
    "bhai": "sibling",
    "sister": "sibling",
    "didi": "sibling",
}


def keyword_category(text: str | None) -> str | None:
    if not text:
        return None
    for category, pattern in _COMPILED:
        if pattern.search(text):
            return category
    return None
