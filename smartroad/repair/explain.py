"""Say the recommendation in words, without letting the words change it.

The decision is made in `recommend` and `plan`, from published tables, and it
is finished before this module runs. What is missing is prose: a road engineer
reading a report wants a paragraph, not a dataclass, and wants it in Uzbek.

An LLM writes that paragraph well and decides nothing well, so it is given
nothing to decide. `brief` freezes the finished decision into a structure; the
model is handed that and asked to phrase it; and `verify` then checks the reply
against the brief before anyone sees it. If a figure moved, or a treatment is
named that was not chosen, the reply is discarded and the deterministic text is
used instead. There is no configuration in which a model's opinion reaches the
reader unchecked.

WHY VERIFY RATHER THAN TRUST. Not because a model is likely to invent a
resurfacing job, but because the failure is silent when it does. A wrong
adjective is obvious and a wrong number is not; nobody proofreads the second
paragraph of a report against a JSON blob. The check costs a few string
comparisons and turns an unbounded risk into a bounded one.

WHAT THE PROSE IS ALLOWED TO ADD. Ordering, connectives, and the ASTM sentence
explaining the mechanism -- which is in the brief, quoted, so it is not the
model's knowledge either. It is not allowed to add a number, a treatment, a
timescale, or a claim about the road that is not in the brief.

NO API KEY IS A SUPPORTED CONFIGURATION. Without one, `explain` returns the
deterministic rendering. It is a complete report; the model makes it read
better and is never the difference between having an answer and not.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Mapping, Sequence

from smartroad.repair.plan import Strategy, value_of
from smartroad.repair.recommend import NONE, Recommendation

#: An OpenAI-compatible chat endpoint. Set the three together; any provider
#: speaking that shape works, and none is named here because the choice of a
#: free tier is the operator's and changes faster than this file will.
ENV_BASE_URL = "SMARTROAD_LLM_BASE_URL"
ENV_API_KEY = "SMARTROAD_LLM_API_KEY"
ENV_MODEL = "SMARTROAD_LLM_MODEL"

LANGUAGES = ("uz", "ru", "en")

#: The four rungs, named. Verification works on these strings, so a translation
#: that drifts from what the prose actually says will fail the check rather
#: than pass a wrong treatment through.
RUNG_LABEL: dict[str, dict[str, str]] = {
    "none": {"uz": "ta'mir talab qilinmaydi", "ru": "ремонт не требуется",
             "en": "no work required"},
    "shoulder_maintenance": {"uz": "saqlash", "ru": "содержание",
                             "en": "routine maintenance"},
    "pothole_patching": {"uz": "yamoqlash", "ru": "ямочный ремонт",
                         "en": "patching"},
    "patching_slurry_seal": {"uz": "joriy ta'mirlash", "ru": "текущий ремонт",
                             "en": "current repair"},
    "resurfacing": {"uz": "mukammal ta'mirlash", "ru": "капитальный ремонт",
                    "en": "resurfacing"},
}

DISTRESS_LABEL: dict[str, dict[str, str]] = {
    "alligator_cracking": {"uz": "to'rsimon (charchoq) yoriq",
                           "ru": "сетка усталостных трещин",
                           "en": "alligator cracking"},
    "block_cracking": {"uz": "bloksimon yoriq", "ru": "блочные трещины",
                       "en": "block cracking"},
    "longitudinal_transverse_cracking": {
        "uz": "bo'ylama va ko'ndalang yoriq",
        "ru": "продольные и поперечные трещины",
        "en": "longitudinal and transverse cracking"},
    "potholes": {"uz": "chuqurcha", "ru": "выбоины", "en": "potholes"},
    "weathering": {"uz": "yemirilish", "ru": "выкрашивание", "en": "weathering"},
    "raveling": {"uz": "tishlashish", "ru": "шелушение", "en": "raveling"},
    "patching_and_utility_cut_patching": {
        "uz": "yamoq", "ru": "заплаты", "en": "patching"},
    "lane_shoulder_drop_off": {"uz": "chekka pasayishi", "ru": "уступ обочины",
                               "en": "lane/shoulder drop-off"},
    "edge_cracking": {"uz": "chekka yorig'i", "ru": "краевые трещины",
                      "en": "edge cracking"},
}

#: What each rung actually involves, said in the reader's language. The
#: English lives on the Rung itself; these are the other two.
WORK_LABEL: dict[str, dict[str, str]] = {
    "none": {"uz": "ta'mir talab qilinmaydi", "ru": "ремонт не требуется"},
    "shoulder_maintenance": {
        "uz": "yoriqlarni mastika bilan to'ldirish, suv qochirishni tozalash, "
              "yo'l yoqasini tiklash",
        "ru": "заливка трещин мастикой, очистка водоотвода, восстановление обочины"},
    "pothole_patching": {"uz": "buzilgan joylarni yamoqlash",
                         "ru": "ямочный ремонт разрушенных участков"},
    "patching_slurry_seal": {"uz": "yamoqlash va yuzani qoplash",
                             "ru": "ямочный ремонт и поверхностная обработка"},
    "resurfacing": {"uz": "yangi yuza qatlamini yotqizish",
                    "ru": "укладка нового слоя износа"},
}

#: The caveats `recommend` can raise, in the two languages the English text is
#: not already in. Keyed by `Caveat.key`, so a caveat added upstream without a
#: translation still reaches the reader -- in English, which is wrong but is
#: not silence.
CAVEAT_TEXT: dict[str, dict[str, str]] = {
    "assumed_severity": {
        "uz": "detektor jiddiylikni bashorat qilmaydi, shuning uchun barcha "
              "nuqsonlar bir xil darajada baholandi; tavsiya shu tanlovga "
              "bog'liq, uni past va yuqori darajada ham hisoblab ko'ring",
        "ru": "детектор не предсказывает степень, поэтому все дефекты оценены "
              "одинаково; рекомендация зависит от этого выбора — пересчитайте "
              "её при низкой и высокой степени"},
    "partly_measured_severity": {
        "uz": "jiddiyliklarning bir qismi yoriq kengligidan o'lchandi, qolgani "
              "taxmin qilindi — ASTM ularni kenglik emas, naqsh yoki chuqurlik "
              "bo'yicha baholaydi, yoki ular kameradan 10 mm chegarasini "
              "ajratib bo'lmaydigan darajada uzoqda",
        "ru": "часть степеней измерена по ширине трещины, остальные приняты по "
              "умолчанию — ASTM оценивает их по рисунку или глубине, а не по "
              "ширине, либо они слишком далеко от камеры, чтобы различить "
              "границу в 10 мм"},
    "measured_severity": {
        "uz": "barcha jiddiyliklar yoriq kengligidan o'lchandi, taxmin "
              "qilinmadi — shuning uchun baho jiddiylik slayderiga bog'liq emas",
        "ru": "все степени измерены по ширине трещины, а не приняты по "
              "умолчанию — поэтому оценка не зависит от ползунка степени"},
    "no_distress_detail": {
        "uz": "bu faqat ball asosida baholandi — qaysi nuqsonlar shu ballni "
              "bergani qayd etilmagan, shuning uchun ta'mir turi mexanizmdan "
              "emas, umumiy holatdan kelib chiqadi; nuqsonlar ro'yxati bo'lsa "
              "tavsiya aniqroq bo'lardi",
        "ru": "оценка сделана только по баллу — какие дефекты его дали, не "
              "зафиксировано, поэтому вид ремонта следует из общего состояния, "
              "а не из механизма разрушения; перечень дефектов уточнил бы "
              "рекомендацию"},
    "no_block_cracking": {
        "uz": "bloksimon yoriq topilmadi; model uni topadigan darajada "
              "o'qitilmagan, Yangizamonda esa qo'l o'lchovida u CDL ning 46 % i "
              "edi, shuning uchun iqlim ta'siridagi yo'l faqat qoplash kerakdek "
              "ko'rinishi mumkin",
        "ru": "блочные трещины не найдены; модель не обучена их находить, а на "
              "Янгизамоне ручной замер дал им 46 % суммы вычетов — поэтому "
              "дорога с климатическим разрушением может выглядеть так, будто ей "
              "нужна лишь герметизация"},
    "below_the_surface": {
        "uz": "nuqson yuza qatlamlaridan pastda paydo bo'lgan; ustiga yangi "
              "qatlam yotqizilsa ham u yana qimirlaydi, shuning uchun bu "
              "ro'yxatdagi ta'mir emas, konstruktiv tekshiruv talab qiladi",
        "ru": "дефект возникает ниже слоёв покрытия; новый слой износа поверх "
              "него снова сдвинется, поэтому нужен конструктивный анализ, а не "
              "ремонт из этого перечня"},
    "detections_excluded": {
        "uz": "bir qism aniqlanishlar o'lchanadigan tasmadan tashqarida qoldi "
              "va tavsiyaga kirmadi",
        "ru": "часть обнаружений оказалась вне измеряемой полосы и не вошла в "
              "рекомендацию"},
    "partial_coverage": {
        "uz": "bu bo'lakning bir qismigina o'lchandi; qolgani — o'lchanmagan "
              "yo'l, sog'ligi ma'lum bo'lgan yo'l emas",
        "ru": "измерена лишь часть этого участка; остальное — неизмеренная "
              "дорога, а не дорога, о которой известно, что она цела"},
}

#: The three strategies `plan.compare` returns, keyed by the name it returns
#: them under. Their English lives on the Strategy; these are the rest.
STRATEGY_LABEL: dict[str, dict[str, str]] = {
    "do_nothing": {"uz": "hech narsa qilmaslik", "ru": "ничего не делать",
                   "en": "do nothing"},
    "treat_now": {"uz": "hozir ta'mirlash", "ru": "ремонтировать сейчас",
                  "en": "treat now"},
    "treat_when_required": {"uz": "talab qilinganda ta'mirlash",
                            "ru": "ремонтировать по необходимости",
                            "en": "treat when required"},
}

HEADINGS: dict[str, dict[str, str]] = {
    "uz": {"state": "Holat", "found": "Nima topildi", "do": "Nima qilish kerak",
           "plan": "Yillar bo'yicha", "caveats": "Diqqat", "cost": "Xarajat",
           "units": "birlik", "years": "yil", "points": "punkt"},
    "ru": {"state": "Состояние", "found": "Что найдено", "do": "Что делать",
           "plan": "По годам", "caveats": "Оговорки", "cost": "Затраты",
           "units": "ед.", "years": "лет", "points": "баллов"},
    "en": {"state": "Condition", "found": "What was found", "do": "What to do",
           "plan": "Over the years", "caveats": "Caveats", "cost": "Cost",
           "units": "units", "years": "years", "points": "points"},
}

SYSTEM_PROMPT = """You are writing one short section of a pavement condition
report for a road authority. You are given a finished engineering decision as
JSON. Your only job is to phrase it in {language} as flowing prose.

Rules, in order of importance:
1. Never state a number that is not in the JSON. Never change one that is.
2. Never name a treatment other than the one in `treatment.label`. Do not
   mention alternatives, do not hedge, do not suggest anything further.
3. Never add a fact about this road that is not in the JSON. You have not seen
   it and you know nothing else about it.
4. Include every entry of `caveats`. They are the limits of the measurement and
   omitting them misrepresents it.
5. Three to five short paragraphs. No headings, no bullet lists, no markdown.
   Plain professional register, addressed to an engineer.

Write only the prose."""


def _label(table: Mapping[str, Mapping[str, str]], key: str, lang: str) -> str:
    return table.get(key, {}).get(lang, key.replace("_", " "))


def _caveat_text(caveat: Any, lang: str) -> str:
    """A caveat in the reader's language, falling back to the English it is.

    An untranslated caveat reaching an Uzbek report in English is a defect, but
    a caveat silently dropped because nobody translated it is a worse one: the
    caveats are the limits of the measurement, and a report that quietly loses
    them overstates what was measured.
    """
    if lang == "en":
        return str(caveat)
    return CAVEAT_TEXT.get(getattr(caveat, "key", ""), {}).get(lang, str(caveat))


def brief(recommendation: Recommendation, *, lang: str = "uz",
          strategies: Mapping[str, Strategy] | None = None,
          where: str | None = None) -> dict[str, Any]:
    """Freeze a finished decision into the only thing the writer may use.

    Everything a sentence could need is here and nothing else is, which is what
    makes `verify` able to say whether a sentence stayed inside it.
    """
    if lang not in LANGUAGES:
        raise ValueError(f"language must be one of {LANGUAGES}, got {lang!r}")

    r = recommendation
    out: dict[str, Any] = {
        "language": lang,
        "where": where,
        "condition": {
            "pci": round(r.pci_now, 1),
            "rating": r.rating_now,
            "scale": "ASTM D6433, 0-100, higher is better",
        },
        "found": [
            {
                "distress": _label(DISTRESS_LABEL, a.distress, lang),
                "severity": a.severity,
                "density_pct": round(a.density_pct, 2),
                "deduct": round(a.deduct, 1),
                "mechanism": a.mechanism,
                "astm_says": a.evidence,
            }
            for a in r.actions if a.drives
        ],
        "treatment": {
            "key": r.rung.key,
            "label": _label(RUNG_LABEL, r.rung.key, lang),
            "work": (r.rung.work if lang == "en"
                     else WORK_LABEL.get(r.rung.key, {}).get(lang, r.rung.work)),
            "chosen_because": r.driver,
        },
        "caveats": [_caveat_text(c, lang) for c in r.caveats],
    }

    if r.rung is not NONE:
        out["treatment"].update({
            "gain_points": round(r.gain, 1),
            "pci_after": round(r.pci_after, 1),
            "rating_after": r.rating_after,
            "cost_units": list(r.cost_units) if r.cost_units else None,
            "cost_basis": "Soataliyev 2024 Table 3.1, relative units",
            "gain_basis": "Mathew & Isaac 2014 Table 1, Delphi expert opinion",
        })

    if strategies:
        base = strategies.get("do_nothing")
        from smartroad.repair.recommend import PCI_REQUIRES_WORK
        out["plan"] = {
            "horizon_years": len(next(iter(strategies.values())).points) - 1,
            "objective": "mean PCI over the period",
            "threshold_pci": round(PCI_REQUIRES_WORK, 1),
            "threshold_basis": "Soataliyev 2024, constraint (3.3): IRI <= 4.5",
            "strategies": [
                {
                    "name": STRATEGY_LABEL.get(key, {}).get(lang, s.name),
                    "mean_pci": round(s.mean_pci, 1),
                    "final_pci": round(s.final_pci, 1),
                    "worst_pci": round(s.worst_pci, 1),
                    "cost_units": round(s.cost_units, 1),
                    "years_below_threshold": s.years_below_threshold,
                    "value": (None if base is None or value_of(s, base) is None
                              else round(value_of(s, base), 3)),
                }
                for key, s in strategies.items()
            ],
        }
    return out


def render(data: Mapping[str, Any]) -> str:
    """The report, written without a model. Complete on its own.

    This is what ships when there is no API key, and it is what ships when the
    model's reply fails `verify`. It is deliberately plain: a template cannot
    write well, but it can be relied on, and a reader who needs the number is
    better served by a table than by a sentence that might have moved it.
    """
    lang = data.get("language", "uz")
    h = HEADINGS.get(lang, HEADINGS["en"])
    cond, treat = data["condition"], data["treatment"]

    lines: list[str] = []
    if data.get("where"):
        lines.append(f"**{data['where']}**\n")
    lines.append(f"**{h['state']}.** PCI {cond['pci']} ({cond['rating']}).")

    if data["found"]:
        lines.append(f"\n**{h['found']}.**")
        for f in data["found"]:
            lines.append(f"- {f['distress']} ({f['severity']}), "
                         f"{f['density_pct']}% — deduct {f['deduct']}. "
                         f"ASTM: {f['astm_says']}")

    lines.append(f"\n**{h['do']}.** {treat['label']} — {treat['work']}.")
    if "gain_points" in treat:
        cost = treat.get("cost_units")
        cost_s = (f" {h['cost']}: {cost[0]:.0f}–{cost[1]:.0f} {h['units']}."
                  if cost else "")
        lines.append(f"PCI {cond['pci']} → {treat['pci_after']} "
                     f"({treat['rating_after']}), +{treat['gain_points']} "
                     f"{h['points']}.{cost_s}")

    if data.get("plan"):
        p = data["plan"]
        lines.append(f"\n**{h['plan']}** ({p['horizon_years']} {h['years']}).")
        for s in p["strategies"]:
            lines.append(f"- {s['name']}: mean PCI {s['mean_pci']}, "
                         f"→ {s['final_pci']}, {s['cost_units']} {h['units']}, "
                         f"{s['years_below_threshold']} × <50.1")

    if data["caveats"]:
        lines.append(f"\n**{h['caveats']}.**")
        lines.extend(f"- {c}" for c in data["caveats"])
    return "\n".join(lines)


def _numbers(text: str) -> set[str]:
    """Numbers in a string, normalised so 84,7 and 84.7 are the same number."""
    return {n.replace(",", ".").rstrip(".0").rstrip(".") or "0"
            for n in re.findall(r"\d+(?:[.,]\d+)?", text.replace("−", "-"))}


def _required_numbers(data: Mapping[str, Any]) -> set[str]:
    """The figures a reader would act on. Everything else may be paraphrased."""
    cond, treat = data["condition"], data["treatment"]
    want = {cond["pci"]}
    for key in ("gain_points", "pci_after"):
        if key in treat:
            want.add(treat[key])
    return _numbers(" ".join(str(v) for v in want))


def verify(data: Mapping[str, Any], text: str) -> list[str]:
    """What is wrong with a written version, or an empty list.

    Three questions, and only three, because a check nobody can explain is a
    check nobody maintains. Did it invent a number. Did it name a treatment
    that was not chosen. Did it drop a caveat.
    """
    lang = data.get("language", "uz")
    problems: list[str] = []
    lowered = text.lower()

    if len(text.strip()) < 40:
        problems.append("the reply is too short to be a report")
        return problems

    said = _numbers(text)
    for n in _required_numbers(data) - said:
        problems.append(f"the figure {n} from the brief is missing")

    allowed = _numbers(json.dumps(data, ensure_ascii=False))
    # A year, a percentage or a count the brief did not carry is a fact the
    # model supplied, and there is nowhere it could have got it.
    invented = {n for n in said - allowed if float(n) >= 2.0}
    if invented:
        problems.append(f"figures not in the brief: {sorted(invented)}")

    # Text the brief itself supplied cannot be the model naming something new,
    # and one rung's label is often a word inside another's description --
    # "joriy ta'mirlash" is done by "yamoqlash va yuzani qoplash", which
    # contains the label of the rung below it. So the brief's own wording is
    # removed before anything is called a foreign treatment.
    treat = data["treatment"]
    residue = lowered
    for phrase in [treat.get("label", ""), treat.get("work", "")] + [
            s["name"] for s in data.get("plan", {}).get("strategies", [])]:
        if phrase:
            residue = residue.replace(str(phrase).lower(), " ")

    chosen = treat["key"]
    for key, labels in RUNG_LABEL.items():
        if key in (chosen, "none"):
            continue
        label = labels.get(lang, "").lower()
        if label and label in residue:
            problems.append(f"names a treatment that was not chosen: {label!r}")

    missing = [c for c in data["caveats"] if not _caveat_present(c, text)]
    if missing:
        problems.append(f"{len(missing)} of {len(data['caveats'])} caveats dropped")
    return problems


def _caveat_present(caveat: str, text: str) -> bool:
    """Whether a caveat survived being rewritten.

    Matching a caveat verbatim would defeat the point of asking for prose, so
    this looks for its longest distinctive words instead. Crude, and it is
    meant to be: it catches a caveat that was dropped, not one that was
    reworded, and dropping is the failure that matters.
    """
    words = [w for w in re.findall(r"[\w']{6,}", caveat.lower())]
    if not words:
        return True
    lowered = text.lower()
    hits = sum(1 for w in words[:8] if w[:6] in lowered)
    return hits >= max(1, min(2, len(words)))


def _post(base_url: str, api_key: str, model: str, messages: list[dict],
          timeout: float) -> str:
    body = json.dumps({"model": model, "messages": messages,
                       "temperature": 0.3}).encode()
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read())
    return payload["choices"][0]["message"]["content"].strip()


def explain(recommendation: Recommendation, *, lang: str = "uz",
            strategies: Mapping[str, Strategy] | None = None,
            where: str | None = None, use_llm: bool = True,
            timeout: float = 20.0) -> tuple[str, dict[str, Any]]:
    """The recommendation in prose, and a note on how it was produced.

    Returns `(text, provenance)`. The provenance says which path was taken and
    why, because "an LLM wrote this" and "a template wrote this because the LLM
    changed a number" are different things to have shipped, and the second is
    worth knowing about.

    Never raises for a network or provider failure. A report that cannot be
    written because a free API tier is rate-limited is not an acceptable
    outcome, and the deterministic text is always there.
    """
    data = brief(recommendation, lang=lang, strategies=strategies, where=where)
    fallback = render(data)
    note: dict[str, Any] = {"source": "template", "brief": data}

    base = os.environ.get(ENV_BASE_URL, "").strip()
    key = os.environ.get(ENV_API_KEY, "").strip()
    model = os.environ.get(ENV_MODEL, "").strip()
    if not use_llm:
        note["reason"] = "not requested"
        return fallback, note
    if not (base and key and model):
        note["reason"] = (f"set {ENV_BASE_URL}, {ENV_API_KEY} and {ENV_MODEL} "
                          f"to have the report written in prose")
        return fallback, note

    language = {"uz": "Uzbek", "ru": "Russian", "en": "English"}[lang]
    try:
        text = _post(base, key, model, [
            {"role": "system", "content": SYSTEM_PROMPT.format(language=language)},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, indent=1)},
        ], timeout)
    except (urllib.error.URLError, TimeoutError, KeyError, ValueError, OSError) as exc:
        note["reason"] = f"{type(exc).__name__}: {exc}"
        return fallback, note

    problems = verify(data, text)
    if problems:
        note.update({"reason": "the reply did not survive verification",
                     "problems": problems, "discarded": text})
        return fallback, note
    note.update({"source": "llm", "model": model})
    return text, note
