"""Checks charts sent as issues, gives them an ID when the owner adds the label "approved", takes them down with "removed".
Everything inside the issue comes from strangers: it is only ever treated as data."""
import base64, hashlib, json, math, os, re, subprocess, time, unicodedata, zlib

LEVELS = ["easy", "medium", "hard", "extreme", "extraextreme"]
KINDS = {"slash", "heavy", "parry"}
EFFECTS = {"backdrop", "water", "slash", "dim", "zoom", "tilt", "turn", "shake", "flash", "petals", "wave", "disc", "words"}
MODELS = {"torii", "stone_lantern", "paper_lantern", "sakura", "bamboo", "pine", "rock", "bridge", "banner", "umbrella", "pagoda", "katana", "fan", "moon"}
SCENE = {"shot": set(), "prop": MODELS, "sky": set(), "weather": {"rain", "snow", "fireflies", "leaves", "petals", "white_petals", "blossoms"}}  # the 3D block, read by game versions after 0.1.4
MAX_JSON, FIRST_ID = 4 << 20, 1001


class Bad(Exception):
    pass


def number(v, low, high, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
        raise Bad(what + " is out of range")
    return round(v, 4)


def text(v, limit):
    if not isinstance(v, str):
        raise Bad("text is missing")
    return "".join(c for c in v if c not in "<>" and unicodedata.category(c) not in ("Cc", "Cf", "Cs")).strip()[:limit].strip()


def decode(body):
    found = re.findall(r"SRCHART1:([A-Za-z0-9+/=]{20,70000})", body or "")
    if len(found) != 1:
        raise Bad("the chart code is missing. Copy it again from the game and paste all of it")
    try:
        z = zlib.decompressobj(31)
        raw = z.decompress(base64.b64decode(found[0], validate=True), MAX_JSON)
        if not z.eof:
            raise Bad("the chart is too big or cut off")
        return json.loads(raw.decode("utf-8")), hashlib.sha256(found[0].encode()).hexdigest()
    except (ValueError, zlib.error, RecursionError):
        raise Bad("the chart code is damaged. Copy it again from the game")


def clean(d, songs):
    """Builds a new document from known fields only, so nothing unexpected is ever published."""
    if not isinstance(d, dict) or not isinstance(d.get("song"), str) or d["song"] not in songs:
        raise Bad("only the songs that come with the game are accepted")
    if d.get("level") not in LEVELS:
        raise Bad("unknown difficulty")
    last = songs[d["song"]]["bars"] * 4 + 4
    chart, rows = d.get("chart"), []
    if not isinstance(chart, dict) or not isinstance(chart.get("notes"), list) or not 20 <= len(chart["notes"]) <= 20000:
        raise Bad("the chart needs 20 to 20000 notes")
    for n in chart["notes"]:
        if not isinstance(n, dict) or n.get("type") not in KINDS:
            raise Bad("unknown note type")
        rows.append({"beat": number(n.get("beat"), 0, last, "a note"), "type": n["type"], "angle": number(n.get("angle", 0), 0, 360, "an angle")})
    fx, effects = d.get("effects") or {}, []
    if not isinstance(fx, dict) or not isinstance(fx.get("effects", []), list) or len(fx.get("effects", [])) > 2000:
        raise Bad("too many effects")
    for e in fx.get("effects", []):
        if not isinstance(e, dict) or e.get("type") not in EFFECTS:
            raise Bad("unknown effect")
        if e.get("file"):
            raise Bad("pictures and videos are not allowed")
        r = {"beat": number(e.get("beat"), 0, 100000, "an effect"), "type": e["type"], "length": number(e.get("length", 0), 0, 256, "an effect length")}
        if "value" in e:
            r["value"] = number(e["value"], -360, 360, "an effect value")
        if "color" in e:
            if not isinstance(e["color"], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", e["color"]):
                raise Bad("unknown color")
            r["color"] = e["color"]
        if e["type"] == "words":
            r["text"] = text(e.get("text", ""), 80)
        effects.append(r)
    scene = []
    raw = fx.get("scene") or []
    if not isinstance(raw, list) or len(raw) + len(effects) > 2000:
        raise Bad("too many effects")
    for e in raw:
        if not isinstance(e, dict) or e.get("type") not in SCENE:
            raise Bad("unknown 3D item")
        r = {"beat": number(e.get("beat"), 0, 100000, "a 3D item"), "type": e["type"], "length": number(e.get("length", 0), 0, 256, "a 3D length")}
        if SCENE[e["type"]]:
            if e.get("model") not in SCENE[e["type"]]:
                raise Bad("unknown 3D model")
            r["model"] = e["model"]
        for k in ("value", "x", "y", "z", "pitch", "yaw", "roll", "size", "motion"):
            if k in e:
                r[k] = number(e[k], -720, 720, "a 3D value")
        if "motion" in r:
            r["motion"] = int(r["motion"])
        if "color" in e:
            if not isinstance(e["color"], str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", e["color"]):
                raise Bad("unknown color")
            r["color"] = e["color"]
        scene.append(r)
    if sum(e["type"] == "prop" for e in scene) > 150:
        raise Bad("too many 3D objects")
    name, author = text(d.get("name"), 40), text(d.get("author"), 40)
    if not name or not author:
        raise Bad("the chart name or your name is missing")
    old = int(number(d.get("id", 0), 0, 99999999, "the old ID"))
    return {"id": old, "revision": 1, "song": d["song"], "level": d["level"], "name": name, "author": author,
            "chart": {"stars": int(number(chart.get("stars", 0), 0, 20, "stars")), "notes": rows}, "effects": {"effects": effects, "scene": scene}}


def owned(old, user, index):
    if old and (str(old) not in index["levels"] or index["levels"][str(old)]["user"] != user):
        raise Bad(f"ID {old} was not sent from this GitHub account, so it cannot be updated from here")


def block(s):
    return "```text\n" + s.replace("`", "'") + "\n```"


def summary(c, songs, sha):
    words = [e["text"] for e in c["effects"]["effects"] if e["type"] == "words"]
    lines = [f"Song: {songs[c['song']]['title']}", f"Difficulty: {c['level']}", f"Name: {c['name']}", f"Author: {c['author']}", f"Notes: {len(c['chart']['notes'])}", f"Effects: {len(c['effects']['effects'])}", f"3D items: {len(c['effects']['scene'])}"]
    if c["id"]:
        lines.append(f"Updates ID: {c['id']}")
    lines.append("Words on screen: " + (" / ".join(words) if words else "none"))
    return "The chart can be read. It gets an ID after it is checked.\n\n" + block("\n".join(lines)) + f"\n<!-- chart {sha} -->"


def publish(c, issue, user, index):
    number_ = c["id"] or index["next"]
    if c["id"]:
        c["revision"] = index["levels"][str(number_)]["revision"] + 1
    else:
        index["next"] += 1
    c["id"] = number_
    index["levels"][str(number_)] = {"issue": issue, "user": user, "revision": c["revision"]}
    return number_


def save(path, d):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))


def gh(*args, stdin=None):
    return subprocess.run(["gh", *args], input=stdin, text=True, encoding="utf-8", capture_output=True, check=True).stdout


def change(edit):
    """Applies edit(index) to the newest levels and pushes. If another chart got there first, starts again from the new state."""
    git = lambda *a, check=True: subprocess.run(["git", *a], check=check).returncode
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    for attempt in range(6):
        git("fetch", "origin", "main")
        git("reset", "--hard", "origin/main")
        index = json.load(open("levels/index.json", encoding="utf-8"))
        message, result = edit(index)
        if message is None:
            return result
        save("levels/index.json", index)
        git("add", "levels")
        git("commit", "-m", message)
        if git("push", "origin", "HEAD:main", check=False) == 0:
            return result
        time.sleep(2 + attempt * 2)
    raise SystemExit("could not push")


def main():
    event = json.load(open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8"))
    repo, issue = os.environ["GITHUB_REPOSITORY"], event["issue"]
    num, user = int(issue["number"]), int(issue["user"]["id"])
    say = lambda s: gh("issue", "comment", str(num), "-R", repo, "--body-file", "-", stdin=s)
    songs, index = (json.load(open(f"levels/{n}.json", encoding="utf-8")) for n in ("songs", "index"))
    label = event.get("label", {}).get("name") if event["action"] == "labeled" else None
    mine = [k for k, v in index["levels"].items() if v["issue"] == num]

    if label == "removed":
        def take_down(index):
            keys = [k for k, v in index["levels"].items() if v["issue"] == num]
            for k in keys:
                if os.path.exists(f"levels/{k}.json"):
                    os.remove(f"levels/{k}.json")
                index["levels"][k]["removed"] = True
            return ("Remove chart " + ", ".join(keys) if keys else None), keys
        mine = change(take_down)
        if mine:
            say("This chart was taken down. Its ID no longer works: " + ", ".join(mine))
        return
    if mine and label is None:
        return  # already published; editing the issue changes nothing
    try:
        d, sha = decode(issue["body"])
        c = clean(d, songs)
        owned(c["id"], user, index)
        if label == "approved":
            if mine:
                raise Bad("this issue already has an ID. Send a new issue with the old ID to update it")
            seen = [x["body"] for x in json.loads(gh("api", f"repos/{repo}/issues/{num}/comments?per_page=100")) if x["user"]["login"] == "github-actions[bot]" and "<!-- chart " in x["body"]]
            if not seen or sha not in seen[-1]:  # the text changed after the owner looked at it
                say(summary(c, songs, sha) + "\n\nThe chart changed after the last check. Look at it again, then remove and add the label once more.")
                return
            def add(index):
                if any(v["issue"] == num for v in index["levels"].values()):
                    raise Bad("this issue already has an ID")
                one = dict(c)
                owned(one["id"], user, index)
                k = publish(one, num, user, index)
                save(f"levels/{k}.json", one)
                return (f"Add chart {k}" if one["revision"] == 1 else f"Update chart {k}"), k
            k = change(add)
            say(f"## ID {k}\n\nIn the game, press **Play by ID** and type **{k}**. It can take about five minutes to appear.")
            gh("issue", "close", str(num), "-R", repo)
        else:
            say(summary(c, songs, sha))
    except Bad as e:
        say("This chart cannot be used yet: " + str(e) + ".\n\nEdit the issue to fix it.")


if __name__ == "__main__":
    main()
