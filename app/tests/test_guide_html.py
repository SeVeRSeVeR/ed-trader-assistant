"""Автотест новой редакции гайда guide/beginner-guide.html (этап 09, §5 спеки).

Проверяет структуру без сети и без сторонних библиотек (stdlib html.parser +
pathlib + re):
- один корневой набор html/body, UTF-8, нет CJK-иероглифов в guide/;
- локальные assets существуют и непусты; у всех <img> есть непустой alt;
- все href="#..." ведут на существующие уникальные id; оглавление покрывает h2;
- нет внешних src=http/srcset и нет <script src= (инлайн-<script> разрешён
  планом 7.4 редакции 02.01.2027);
- структурная проверка прогрессии заработка: 5–6 глав этапов (id="stage-N"),
  у каждой — «Предпочтительный способ» (карточка id="pref-N"), таблица с
  обязательными колонками и ≥6 строк механик, детальный блок с расчётом цикла
  и модульным перечнем;
- нет маркеров склеек «[продолжение]»/«TODO»/«вставить позже»;
- ссылки app/ship_guide.py и app/window.py на разделы гайда (§9–10) ведут на
  реально существующие разделы про корабли/лестницы (не про «гидравлику»).

Запуск: python app/tests/test_guide_html.py — exit 0 при зелёных проверках.
"""
from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

# Консоль Windows может быть cp1251 — переводим вывод в UTF-8 с заменой,
# чтобы тест не падал на кириллице/спецсимволах (как в run_all.py).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "guide" / "beginner-guide.html"

FAILURES: list[str] = []


def ok(cond: bool, msg: str) -> None:
    if cond:
        print("  OK:", msg)
    else:
        print("  FAIL:", msg)
        FAILURES.append(msg)


CJK_RE = re.compile(r"[\u3400-\u9fff]")

REQUIRED_COLUMNS = [
    "Механика (категория)",
    "Суть и что нужно",
    "Плюсы",
    "Минусы и риски",
    "Заработок CR/ч",
    "Сложность",
    "Риск потери капитала",
]
MIN_MECHANIC_ROWS = 6


class GuideParser(HTMLParser):
    """Собирает id, якоря, картинки, внешние ресурсы и заголовки."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.anchor_hrefs: list[str] = []
        self.imgs: list[tuple[str, str]] = []  # (src, alt)
        self.external: list[str] = []  # src/srcset на http
        self.h2_texts: list[str] = []
        self.toc_targets: list[str] = []  # href из <nav class="toc">
        self.section_ids: list[str] = []
        self._in_toc = 0
        self._h2_depth = 0
        self._cur_h2: list[str] = []
        self._in_section = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav" and "toc" in (a.get("class") or ""):
            self._in_toc += 1
        if a.get("id"):
            self.ids.append(a["id"])
            if tag == "section":
                self.section_ids.append(a["id"])
        href = a.get("href") or ""
        if href.startswith("#"):
            self.anchor_hrefs.append(href[1:])
            if self._in_toc:
                self.toc_targets.append(href[1:])
        if tag == "img":
            self.imgs.append((a.get("src") or "", a.get("alt") or ""))
        for attr in ("src",):
            v = a.get(attr) or ""
            if v.startswith("http"):
                self.external.append("%s=%s" % (attr, v))
        if a.get("srcset"):
            self.external.append("srcset=%s" % a["srcset"])
        if tag == "h2":
            self._h2_depth = 1
            self._cur_h2 = []
        elif self._h2_depth:
            self._h2_depth += 1

    def handle_endtag(self, tag):
        if tag == "nav" and self._in_toc:
            self._in_toc -= 1
        if self._h2_depth and tag == "h2":
            self._h2_depth = 0
            self.h2_texts.append("".join(self._cur_h2).strip())
        elif self._h2_depth:
            self._h2_depth -= 1

    def handle_data(self, data):
        if self._h2_depth:
            self._cur_h2.append(data)


def main() -> int:
    ok(GUIDE.exists(), "guide/beginner-guide.html существует")
    if FAILURES:
        return 1
    raw = GUIDE.read_bytes()
    try:
        html = raw.decode("utf-8")
        ok(True, "файл декодируется как UTF-8")
    except UnicodeDecodeError as exc:
        ok(False, "UTF-8: %s" % exc)
        return 1

    # 1. Целостность документа (один корневой набор).
    for tag, cnt in (("<html", 1), ("</html>", 1), ("<body", 1), ("</body>", 1)):
        ok(html.count(tag) == cnt, "ровно %d %s в документе (найдено %d)"
           % (cnt, tag, html.count(tag)))

    # 2. Маркеры склеек/мусора.
    for marker in ("[продолжение]", "TODO", "вставить позже"):
        ok(marker not in html, "нет маркера %r" % marker)

    # 3. CJK-иероглифы в guide/ (сам HTML + текстовые файлы папки).
    ok(not CJK_RE.search(html), "в HTML нет CJK-иероглифов")
    cjk_files = []
    for p in sorted(GUIDE.parent.rglob("*")):
        if p.suffix in (".html", ".md", ".css", ".js") and p.is_file():
            try:
                if CJK_RE.search(p.read_text(encoding="utf-8", errors="ignore")):
                    cjk_files.append(str(p.relative_to(ROOT)))
            except OSError:
                pass
    ok(not cjk_files, "CJK отсутствует во всех текстовых файлах guide/ (%s)"
       % (cjk_files or "чисто"))

    parser = GuideParser()
    parser.feed(html)

    # 4. Уникальность id и разрешимость якорей.
    dups = sorted({i for i in parser.ids if parser.ids.count(i) > 1})
    ok(not dups, "id уникальны (дубли: %s)" % (dups or "нет"))
    id_set = set(parser.ids)
    bad_anchors = sorted({h for h in parser.anchor_hrefs if h not in id_set})
    ok(not bad_anchors, "все href=\"#...\" ведут на существующие id (%s)"
       % (bad_anchors or "все"))

    # 5. Оглавление покрывает все h2-разделы (каждый <section id> в toc).
    sec_ids = [s for s in parser.section_ids if s.startswith("sec-")]
    uncovered = [s for s in sec_ids if s not in parser.toc_targets]
    ok(sec_ids and not uncovered,
       "оглавление покрывает все %d секций h2 (не покрыты: %s)"
       % (len(sec_ids), uncovered or "нет"))
    toc_h2 = [t for t in parser.h2_texts if t != "Содержание"]
    ok(len(parser.toc_targets) == len(toc_h2),
       "число ссылок оглавления (%d) = числу h2-разделов (%d)"
       % (len(parser.toc_targets), len(toc_h2)))

    # 6. Картинки: локальные, существуют, непусты, alt непустой.
    ok(parser.imgs, "в гайде есть <img>")
    bad_img = []
    for src, alt in parser.imgs:
        if src.startswith("http") or not src.startswith("assets/"):
            bad_img.append(src)
            continue
        f = GUIDE.parent / src
        if not f.exists() or f.stat().st_size == 0:
            bad_img.append(src + " (нет/пусто)")
        if not alt.strip():
            bad_img.append(src + " (пустой alt)")
    ok(not bad_img, "все %d картинок локальные, существующие, непустые, с alt (%s)"
       % (len(parser.imgs), bad_img or "чисто"))

    # 7. Внешние ресурсы (картинки/скрипты/стили на http, srcset).
    ok(not parser.external, "нет внешних src=http/srcset (%s)"
       % (parser.external or "чисто"))
    # Редакция 02.01.2027 (план 7.4, night-fit): минимальный инлайн-<script>
    # РАЗРЕШЁН (фильтр заголовков и «↑ Наверх», без CDN, офлайн); запрещены
    # внешние скрипты <script src=> и CDN-ссылки.
    ok("<script src=" not in html.lower(),
       "нет <script src= (офлайн-гайд без CDN); инлайн-<script> разрешён планом 7.4")
    ok("cdn." not in html.lower() and "googleapis" not in html.lower(),
       "нет ссылок на CDN/внешние шрифты")

    # 8. Структура прогрессии заработка: этапы 0..N (5–6 глав).
    stage_ids = sorted({int(m) for m in re.findall(r'id="stage-(\d+)"', html)})
    ok(5 <= len(stage_ids) <= 6 and stage_ids == list(range(len(stage_ids))),
       "найдено %d глав этапов с id=\"stage-N\": %s" % (len(stage_ids), stage_ids))
    for n in stage_ids:
        sec_m = re.search(r'<section id="sec-\d+">(?:(?!</section>).)*?id="stage-%d"(.*?)</section>' % n,
                          html, re.S)
        ok(sec_m is not None, "этап %d: секция с id=\"stage-%d\" найдена" % (n, n))
        if not sec_m:
            continue
        chunk = sec_m.group(1)
        # карточка предпочтительного способа
        ok("Предпочтительный способ" in chunk, "этап %d: есть «Предпочтительный способ»" % n)
        ok('id="pref-%d"' % n in chunk, "этап %d: карточка id=\"pref-%d\" на месте" % (n, n))
        # таблица с обязательными колонками
        missing_cols = [c for c in REQUIRED_COLUMNS if c not in chunk]
        ok(not missing_cols, "этап %d: таблица механик со всеми обязательными колонками (%s)"
           % (n, missing_cols or "все"))
        # ≥6 строк механик в таблице этапов
        tables = re.findall(r'<table class="stages">(.*?)</table>', chunk, re.S)
        rows = 0
        for t in tables:
            rows += len(re.findall(r"<tr>", t)) - 1  # минус заголовок
        ok(rows >= MIN_MECHANIC_ROWS,
           "этап %d: строк механик не меньше %d (найдено %d)" % (n, MIN_MECHANIC_ROWS, rows))
        # детальный блок: расчёт цикла + модульный перечень + пункты а)-ж)
        pref_m = re.search(r'<div class="stage-card" id="pref-%d">(.*?)\n</div>\s*\n<h3>' % n,
                           chunk, re.S)
        ok(pref_m is not None, "этап %d: блок stage-card распарсен" % n)
        if pref_m:
            card = pref_m.group(1)
            letters = ["а)", "б)", "в)", "г)", "д)", "е)", "ж)"]
            miss_letters = [l for l in letters if l not in card]
            ok(not miss_letters, "этап %d: расписка а)–ж) полная (%s)"
               % (n, miss_letters or "все"))
            ok("цикл" in card.lower() and "CR/ч" in card,
               "этап %d: детальный блок содержит расчёт цикла и CR/ч" % n)
            ok("Cargo Rack" in card or "Грузовой трюм" in card or "модул" in card.lower(),
               "этап %d: детальный блок содержит модульный перечень" % n)
        # паспорт и типичные ошибки
        ok("Паспорт этапа" in chunk, "этап %d: есть паспорт этапа" % n)
        ok("Типичные ошибки" in chunk, "этап %d: есть типичные ошибки" % n)

    # Дорожная карта и шкала сложности в начале блока заработка.
    ok("Дорожная карта заработка" in html, "есть «Дорожная карта заработка»")
    ok("Шкала сложности" in html, "есть единая шкала сложности 1–5")

    # 9. Ссылки ship_guide/window на разделы гайда: §9–10 существуют и тематические.
    for rel in ("app/ship_guide.py", "app/window.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        refs = re.findall(r"§(\d+)(?:[–-](\d+))?", src)
        nums = set()
        for a, b in refs:
            nums.add(int(a))
            if b:
                nums.add(int(b))
        if not nums:
            ok(True, "%s: ссылок на §разделы гайда нет — проверять нечего" % rel)
            continue
        missing = [n for n in sorted(nums) if 'id="sec-%d"' % n not in html]
        ok(not missing, "%s: все §-ссылки гайда (%s) существуют в HTML (нет: %s)"
           % (rel, sorted(nums), missing or "нет"))
        # §9–10 (если используются) — про корабли/лестницы, не про «гидравлику»
        for n in (9, 10):
            if n in nums:
                m = re.search(r'<section id="sec-%d">(.*?)</section>' % n, html, re.S)
                if m:
                    body = m.group(1).lower()
                    ok(("кораб" in body and ("лестниц" in body or "тир-лист" in body
                                             or "заработок" in body)),
                       "%s: §%d гайда тематически про корабли/лестницы заработков" % (rel, n))

    print()
    if FAILURES:
        print("RESULT: FAIL — %d проверок провалено" % len(FAILURES))
        return 1
    print("RESULT: OK — test_guide_html зелёный")
    return 0


if __name__ == "__main__":
    sys.exit(main())