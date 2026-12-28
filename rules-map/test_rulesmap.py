import json
import unittest
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from build import OUTPUT, classify, excluded, related, select_pages, summary, topic_for
from collect import AGREEMENTS, AGREEMENT_TEMPLATE, creation_dates, project_agreements, skip_reason


def page(title="Страница", text="", cats=()):
    return dict(title=title, text=text, cats=list(cats))


class FilterTests(unittest.TestCase):
    def test_project_membership(self):
        project = {"ns": 104, "pageid": 8, "title": "Проект:Кино/Пример"}
        portal = {"ns": 100, "pageid": 9, "title": "Портал:Кино/Пример"}
        template_only = {"ns": 104, "pageid": 10, "title": "Проект:Кино/Вторая страница"}
        answers = [
            {"query": {"categorymembers": [project, portal]}},
            {"query": {"embeddedin": [project, template_only]}},
        ]
        with (
            TemporaryDirectory() as directory,
            patch("collect.CACHE", Path(directory)),
            patch("collect.query", side_effect=answers),
        ):
            result = project_agreements()
            self.assertEqual(result, project_agreements())
        self.assertEqual(set(result), {8, 10})
        self.assertTrue(result[8]["categorymembers"] and result[8]["embeddedin"])
        self.assertNotIn("categorymembers", result[10])

    def test_bulk_branches(self):
        counts = Counter({"Форум": 100, "Именование статей": 30})
        self.assertIsNone(skip_reason("Форум", counts))
        self.assertIsNone(skip_reason("Именование статей/Уточнения", counts))
        self.assertEqual(skip_reason("Форум/Вопросы", counts), "Массовые подстраницы")

    def test_archive_is_not_a_guide_to_archiving(self):
        for title in ("Форум/Архив/2017", "Другое/Архив 1", "Введение (архив)"):
            self.assertEqual(skip_reason(title, Counter()), "Архивы")
        self.assertIsNone(skip_reason("Как архивировать страницы обсуждения", Counter()))
        self.assertEqual(excluded(page(cats=["Архивы заявок на статус бюрократа"])), "Архивы")

    def test_service(self):
        self.assertTrue(excluded(page("КПМ/сегодня")))
        self.assertTrue(excluded(page(text="{{soft redirect|meta:Help}}")))
        self.assertTrue(excluded(page("Skype/Лог1")))
        self.assertFalse(excluded(page("Гаджеты/Обсуждения")))
        self.assertFalse(excluded(page("Форум/Правила", cats=["Правила и руководства"])))


class ContentTests(unittest.TestCase):
    def test_april_fools_front_page(self):
        humor = ("Викикультура", "Юмор")
        for title in (
            "Заглавная страница 1 апрѣля 2019 года/Хорошія статьи",
            "Заглавная страница 1 апреля 2020 года",
            "Заглавная страница 1 апреля 2030 года/Избранная статья",
        ):
            self.assertEqual(topic_for(page(title)), humor)
        self.assertEqual(topic_for(page("Присвоение флага", cats=["1 апреля 2025"])), humor)
        self.assertNotEqual(topic_for(page("Заглавная страница/Изображения")), humor)

    def test_branch_topics_and_independent_subpages(self):
        for title, sub in (
            ("Статистика/Заблокированные администраторы", "История и статистика"),
            ("Выживаемость статей/Атипичные удаления", "История и статистика"),
            ("Награды за работу/Таблица", "Юмор"),
            ("Инструменты/Типографская раскладка", "Интерфейс и скрипты"),
            ("Оформление статей/Заглавные буквы в английских названиях", "Язык и стиль"),
            ("Юзербоксы/Статистика", "История и статистика"),
        ):
            with self.subTest(title=title):
                self.assertEqual(topic_for(page(title))[1], sub)
        self.assertEqual(topic_for(page("Инструменты/Пример", cats=["Юмор:Советы"]))[1], "Юмор")
        self.assertIsNone(topic_for(page("Многоязыковая поддержка"), for_similarity=True))
        project = dict(page("Проект:Кино/Статистика/Значимость"), ns=104)
        self.assertEqual(topic_for(project)[1], "Критерии значимости")

    def test_disambiguation(self):
        for marker in ("Дизамбиг", "неоднозначность|nocat=1", "disambig|аббревиатуры", "Шаблон:Dab"):
            p = page("НИ", "* [[ВП:АИ]]\n{{" + marker + "}}")
            self.assertEqual(classify(p)[:2], ("Страница значений", "Без отметки"))
        for text in ("{{Значения|НИ}}", "<nowiki>{{дизамбиг}}</nowiki>", "<!--{{dab}}-->", "{{Тест|{{dab}}}}"):
            self.assertEqual(classify(page(text=text))[0], "Другие страницы")
        guide = page("Неоднозначность", "{{Неоднозначность}}", ["Руководства", "Неоднозначность"])
        self.assertEqual(classify(guide)[:2], ("Руководство", "Принято"))
        self.assertEqual(classify(page(text="{{Дизамбиг}}", cats=["Пародии на статьи"]))[0], "Другие страницы")

    def test_project_status_is_independent_of_type(self):
        source = {"embeddedin": True, "categorymembers": True}
        p = page("Проект:Киберспорт/Оформление статей", "{{Внимание|Данное соглашение устарело.}}")
        kind, status, evidence = classify(p, source)
        self.assertEqual((kind, status), ("Соглашение проекта", "Устарело"))
        self.assertEqual(evidence, [AGREEMENTS, AGREEMENT_TEMPLATE, "Шаблон:Внимание"])
        self.assertEqual(classify(page(text="{{Обновить}}"), source)[1], "Нужно обновить")

    def test_project_links(self):
        items = {
            1: page("Пример", "[[ПРО:СОАИМ]] [[Проект:Кино/Фильмы]]"),
            2: page("Проект:Аниме и манга/Стандарт"),
            3: page("Проект:Кино/Фильмы"),
        }
        _, counts = related(items, {2: ["ПРО:СОАИМ"]})
        self.assertEqual(counts, {2: 1, 3: 1})

    def test_policy_and_guidance(self):
        self.assertEqual(classify(page(cats=["Правила", "Обсуждаемые правила"]))[:2], ("Правило", "Принято"))
        self.assertEqual(
            classify(page(cats=["Руководства, регулирующие поведение участников"]))[0], "Руководство"
        )
        self.assertEqual(classify(page(cats=["Правила и руководства", "Эссе по алфавиту"]))[0], "Эссе")

    def test_non_active_states(self):
        for cat, status in (
            ("Устаревшие проекты правил", "Устарело"),
            ("Отвергнутые проекты правил", "Отклонено"),
            ("Отменённые правила", "Отменено"),
        ):
            self.assertEqual(classify(page(cats=[cat, "Разрабатываемые проекты правил"]))[1], status)

    def test_age_is_not_evidence(self):
        p = page(cats=["История нашего раздела", "Страницы, использующие устаревший тег source"])
        p["date"] = "2001-01-01"
        self.assertEqual(classify(p)[1], "Без отметки")
        self.assertEqual(classify(page(text="{{Историческая страница}}"))[1], "Историческая")

    def test_update_templates_and_examples(self):
        for name in ("обновить", "Устарело", "Update"):
            self.assertEqual(
                classify(page(text="== Раздел ==\n{{" + name + "|дата=2026}}"))[1], "Нужно обновить"
            )
        for text in ("<!--{{Обновить}}-->", "<nowiki>{{устарело}}</nowiki>", "{{{устарело|}}}"):
            self.assertEqual(classify(page(text=text))[1], "Без отметки")

    def test_summary(self):
        p = page(text="{{Кратко|Использовать [[ВП:АИ|авторитетные источники]] в статье.}}\n== Текст ==")
        self.assertEqual(summary(p), "Использовать авторитетные источники в статье.")

    def test_similarity_redirects_and_self_links(self):
        items = {
            1: page("Пример", "[[ВП:АИ#Примечание]] [[Википедия:Пример]]"),
            2: page("Авторитетные источники"),
            3: page("Именование статей/Уточнения"),
        }
        scores, counts = related(items, {2: ["АИ"]})
        self.assertEqual(counts, {2: 1})
        self.assertGreater(scores[1][2], 0)
        self.assertEqual(topic_for(items[2]), ("Источники и факты", "Авторитетность"))
        self.assertEqual(topic_for(items[3]), ("Язык и оформление", "Именование"))

    def test_creation_date_survives_rename_and_daily_cache_change(self):
        pages = {7: dict(title="Старая", date="2026-01-02")}
        with TemporaryDirectory() as root, patch("collect.query") as api:
            api.return_value = {"query": {"pages": [
                {"pageid": 7, "revisions": [{"timestamp": "2007-03-16T23:19:00Z"}]}
            ]}}
            with patch("collect.CACHE", Path(root) / "day1"):
                self.assertEqual(creation_dates(pages), {7: "2007-03-16"})
            pages[7]["title"] = "Новая"
            with patch("collect.CACHE", Path(root) / "day2"):
                self.assertEqual(creation_dates(pages), {7: "2007-03-16"})
            api.assert_called_once_with(prop="revisions", pageids=7, rvprop="timestamp", rvdir="newer", rvlimit=1)

    def test_missing_history_does_not_invent_date(self):
        with TemporaryDirectory() as root, patch("collect.CACHE", Path(root) / "today"), patch("collect.query") as api:
            api.return_value = {"query": {"pages": [{"missing": True}]}}
            with self.assertRaises(ValueError):
                creation_dates({42: dict(date="2026-01-02")})
            self.assertFalse((Path(root) / "created.json").exists())

    def test_exclusion_index_records_actual_reason_and_namespace(self):
        source = {1: "Форум/Архив/2018/01", 2: "Пресса о Википедии/Статья", 3: "Обзор", 4: "Сводка/"}
        keep = {2: source[2], 3: source[3], 4: source[4], 5: "Проект:Спорт/Правила"}
        pages = {i: page(source[i]) for i in (2, 3, 4)}
        selected, index = select_pages(source, keep, pages)
        self.assertEqual(set(selected), {3})
        self.assertEqual(index, {
            "Архивы": [{"root": "Википедия:Форум", "tails": ["/Архив/2018/01"], "ids": [1]}],
            "Заявки, журналы и серии однотипных страниц": [
                {"root": "Википедия:Пресса о Википедии", "tails": ["/Статья"], "ids": [2]},
            ],
            "Служебные страницы": [{"root": "Википедия:Сводка", "tails": ["/"], "ids": [4]}],
            "Недоступны при загрузке": [{"root": "Проект:Спорт", "tails": ["/Правила"], "ids": [5]}],
        })

    def test_manual_choices_override_both_selection_stages(self):
        source = {1: "Форум/Архив/2018/01", 2: "Пресса о Википедии/Статья", 3: "Обзор", 4: "Новая"}
        pages = {i: page(source[i]) for i in (1, 2, 3)}
        choices = {"1": "include", "2": "include", "3": "exclude", "4": "include"}
        with patch("collect.titles", return_value=source), patch("collect.collect_categories", return_value={}), \
                patch("collect.project_agreements", return_value={}):
            from collect import candidates
            keep = candidates(choices)
            self.assertEqual(keep, source)
            self.assertNotIn(1, candidates({"1": "auto"}))
        selected, index = select_pages(source, keep, pages, choices)
        self.assertEqual(set(selected), {1, 2})
        self.assertEqual(index["Исключены вручную"][0]["ids"], [3])
        self.assertEqual(index["Недоступны при загрузке"][0]["ids"], [4])
        self.assertEqual(set(select_pages(source, keep, pages, {"3": "auto"})[0]), {1, 3})

    def test_soft_redirects_in_one_service_group(self):
        source = {1: "Журнал", 2: "Копия/Страница", 3: "Обычное перенаправление"}
        pages = {1: page(source[1], "{{Soft redirect|meta:Target}}"),
                 2: page(source[2], "{{Мягкое перенаправление|en:Example}}"),
                 3: page(source[3], "#ПЕРЕНАПРАВЛЕНИЕ [[Цель]]")}
        selected, index = select_pages(source, source, pages)
        self.assertFalse(selected)
        groups = [b for b in index["Служебные страницы"] if b.get("group") == "Мягкие перенаправления"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["ids"], [1, 2])
        self.assertEqual(groups[0]["tails"], ["Журнал", "Копия/Страница"])

    @unittest.skipUnless(OUTPUT.is_file(), "Сначала собрать снимок через build.py")
    def test_snapshot_integrity(self):
        data = json.loads(
            OUTPUT.read_text("utf-8").removeprefix("window.RULESMAP=").strip().removesuffix(";")
        )
        pages = data["pages"]
        ids = {p["id"] for p in pages}
        navigation = {p["id"] for p in pages if p["kind"] == "Страница значений"}
        self.assertEqual(len(ids), len(pages))
        self.assertEqual(len(ids) + sum(data["excluded"].values()), data["total"])
        self.assertEqual(data["projects"], sum(p["ns"] == 104 for p in pages))
        omitted = set()
        self.assertEqual(set(data["exclusionIndex"]), set(data["excluded"]))
        for reason, branches in data["exclusionIndex"].items():
            titles = {b["root"] + tail for b in branches for tail in b["tails"]}
            for b in branches:
                self.assertEqual(len(b["ids"]), len(b["tails"]))
                self.assertTrue(ids.isdisjoint(b["ids"]))
                ids.update(b["ids"])
            self.assertEqual(len(titles), data["excluded"][reason])
            self.assertTrue(omitted.isdisjoint(titles))
            omitted.update(titles)
        for p in pages:
            self.assertNotIn(("Википедия:" if p["ns"] == 4 else "") + p["title"], omitted)
            self.assertLessEqual(date.fromisoformat(p["created"]), date.fromisoformat(p["date"]))
            self.assertNotIn("editor", p)
            self.assertEqual(p["modified"] is None, p["modifiedRev"] is None)
            if p["modified"]:
                self.assertLessEqual(date.fromisoformat(p["created"]), date.fromisoformat(p["modified"]))
                self.assertLessEqual(p["modified"], p["date"])
                if p["rev"] == p["modifiedRev"]:
                    self.assertEqual(p["modified"], p["date"])
            if p["ns"] == 104:
                self.assertTrue(p["title"].startswith("Проект:"))
                self.assertEqual(p["kind"], "Соглашение проекта")
                self.assertTrue({AGREEMENTS, AGREEMENT_TEMPLATE}.intersection(p["evidence"]))
            self.assertIn(p["topic"], data["topics"])
            self.assertTrue(set(p["similar"]) <= ids)
            self.assertFalse(navigation.intersection(p["similar"]))
            self.assertEqual(p["topic"] == "Навигация", p["id"] in navigation)
            self.assertNotIn(p["id"], p["similar"])
            self.assertNotIn("/Архив", p["title"])
            if p["status"] != "Без отметки":
                self.assertTrue(p["evidence"])


if __name__ == "__main__":
    unittest.main()
