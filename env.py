"""Reads and writes .env (KEY=value lines), which holds your own links (like Notion pages)
so they stay out of git. See .env.example for the keys. No extra packages needed."""
import json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(HERE, ".env")


def load():
    """Values from .env; a real environment variable with the same name wins."""
    vals = {}
    if os.path.exists(ENV_PATH):
        for line in open(ENV_PATH, encoding="utf-8"):
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m and not line.lstrip().startswith("#"):
                vals[m.group(1)] = m.group(2).strip("'\"")
    vals.update({k: v for k, v in os.environ.items() if k in vals})
    return vals


def get(key, default=None):
    return os.environ.get(key) or load().get(key) or default


def set(key, value):
    """Add or update one KEY=value line in .env, keeping everything else as it is."""
    lines = open(ENV_PATH, encoding="utf-8").read().splitlines() if os.path.exists(ENV_PATH) else []
    new = "%s=%s" % (key, value)
    for i, line in enumerate(lines):
        if re.match(r"^\s*%s\s*=" % re.escape(key), line):
            lines[i] = new
            break
    else:
        lines.append(new)
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


CARDS_KEY = "NOTION_CARDS"


def card_urls():
    """NOTION_CARDS in .env: one JSON object of card folder name -> Notion link, e.g.
    NOTION_CARDS={"card1_alola_math_quest": "https://...", "card2_tapu_koko": "https://..."}"""
    raw = get(CARDS_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise SystemExit("%s in .env isn't valid JSON. It should look like:\n"
                         '%s={"card1_name": "https://...", "card2_name": "https://..."}' % (CARDS_KEY, CARDS_KEY))
    return data if isinstance(data, dict) else {}


def card_url(card_name):
    return card_urls().get(card_name)


def set_card_url(card_name, url):
    """Add or update one card's link inside NOTION_CARDS (other cards are kept)."""
    cards = card_urls()
    cards[card_name] = url
    set(CARDS_KEY, json.dumps(dict(sorted(cards.items())), ensure_ascii=False))
