import unittest
from unittest.mock import patch

from kartoteka.analysis import COORDINATE_OPTIONS, analyze, lua_pattern_matches
from kartoteka.wiki import CARD_CATEGORY, WikiError, extract_td, fetch_card_catalog, fetch_properties, property_details, scan, template_data


class AnalyzeCard(unittest.TestCase):
    def test_recovers_card_with_comparison_in_nested_expression(self):
        raw = """{{Карточка
|изображение={{#if: {{#switch: {{{ключ|}}}|#default={{#if: {{wikidata|P233|2={{{строка|}}}}} | {{#ifexpr: 2 <= 12 | 1 }} }} }} | {{{изображение|}}} }}
|метка1=Состояние
|текст1={{{состояние|}}}
}}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertTrue(card["supported"])
        self.assertFalse(card["uncertain"])
        row = next(row for row in card["rows"] if row["name"] == "состояние")
        self.assertEqual(row["fields"], [{"slot": "текст1", "heading": "Состояние"}])
        self.assertEqual(row["wikidataTarget"]["edit"]["at"], raw.index("\n}}"))

    def test_explicit_caption_is_an_image_option_outside_image_helpers(self):
        raw = "{{Карточка|вверху2={{{Подпись|}}}|текст1={{{Подпись автора|}}}}}"
        rows = {row["name"]: row for row in analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"]}
        self.assertTrue(rows["Подпись"]["imageOption"])
        self.assertNotIn("imageOption", rows["Подпись автора"])

    def test_image_options_exclude_the_filename_and_inputs_used_elsewhere(self):
        raw = """{{Карточка
|изображение={{Форматирование изображения|{{{Фото|}}}|2={{{ширина|{{{градус|}}}}}}|caption={{{подпись|}}}|alt={{{тема|}}}}}
|изображение2={{wikidata|P18|{{{Изображение|}}}|size={{{размер|}}}|alt={{{описание|}}}}}
|метка1=Тема
|текст1={{{тема|}}}
}}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        rows = {row["name"]: row for row in card["rows"]}
        self.assertEqual({name for name, row in rows.items() if row.get("imageOption")},
                         {"ширина", "подпись", "размер", "описание"})
        self.assertEqual(rows["ширина"]["aliases"], ["градус"])
        self.assertEqual(rows["Изображение"]["properties"][0]["id"], "P18")

    def test_recovers_card_with_external_link_across_conditional_branches(self):
        raw = """{{Карточка
        |метка1 = [[Тест|Код]]
        |текст1 = {{{код|{{{ID|}}}}}}
        |викиданные1 = P1
        |текст2 = {{#if: {{{тема|}}} | [https://example.org/{{{тема|}}} | [https://example.com/{{{тема|}}} }} {{{подпись|}}}]
        |метка3 = Примечание
        |текст3 = {{{примечание|}}}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertTrue(card["supported"])
        self.assertTrue(card["uncertain"])
        self.assertEqual(card["newFieldAnchor"]["at"], raw.index("\n        }}"))
        self.assertEqual(card["newFieldAnchor"]["nextNumber"], 4)
        without_tail = raw.split("|метка3")[0] + "}}"
        self.assertNotIn("newFieldAnchor", analyze(without_tail, {"Карточка"}, {"Wikidata"}, {}))
        rows = {row["name"]: row for row in card["rows"]}
        self.assertEqual(rows["код"]["aliases"], ["ID"])
        self.assertEqual(rows["код"]["properties"][0]["heading"], "Код")
        self.assertEqual(rows["примечание"]["wikidataTarget"]["edit"]["at"], raw.index("\n        }}"))

    def test_differentiates_unreadable_card_from_absent_card(self):
        result = analyze("{{Карточка|текст1=пример", {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual(result, {"supported": False, "analysisFailed": True})
        result = analyze("<noinclude>{{Карточка|текст1=пример}}</noinclude>", {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual(result, {"supported": False})

    def test_wikidata_else_branch_belongs_to_the_manual_list_parameter(self):
        raw = """{{Карточка
        |метка16 = Число&nbsp;серий
        |текст16 = {{wikidata|P1113|{{{число серий|}}}|from={{{from|}}}}}
          {{#if: {{{список серий|}}} | <span>([[{{{список серий|}}}|список серий]])</span>
          | {{if-wikidata|P1811|3=({{wikidata|P1811|text=список серий|from={{{from|}}}}})|from={{{from|}}}}} }}
        }}"""
        rows = [row for row in analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"] if row["name"] != "from"]
        self.assertEqual([row["name"] for row in rows], ["число серий", "список серий"])
        self.assertEqual([[prop["id"] for prop in row["properties"]] for row in rows], [["P1113"], ["P1811"]])
        self.assertTrue(rows[1]["properties"][0]["conditional"])

    def test_suggestion_only_for_unambiguous_numbered_text_fields(self):
        raw = """{{Карточка
        |текст1 = {{{студия|}}}
        |викиданные1 =
        |текст2 = {{{имя|}}} {{{роль|}}}
        |текст3 = {{{дата|}}}
        |текст4 = {{{дата|}}}
        |викиданные4 = {{{селектор|}}}
        |текст5 = {{wikidata|{{{свойство|}}}|{{{место|}}}}}
        |изображение = {{{фото|}}}
        |текст6 = {{{награда|}}}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        targets = {row["name"]: {key: target[key] for key in ("number", "replace")}
                   for row in card["rows"] if (target := row.get("wikidataTarget"))}
        self.assertEqual(targets, {"студия": {"number": 1, "replace": True},
                                   "награда": {"number": 6, "replace": False}})

    def test_suggestion_ignores_inputs_used_only_in_a_guarded_suffix(self):
        raw = """{{Карточка
        |текст18 = {{{Игры|}}}
        |текст19 = {{{Очки|{{{Баллы|}}}}}} {{#if: {{{Очки|{{{Баллы|}}}}}} | {{#if: {{{Игры|}}} | {{#expr: {{{Очки|{{{Баллы}}}}}} / {{{Игры}}}}} }} }}
        |викиданные19 =
        |текст20 = {{{Год|}}}{{#if: {{{Команда|}}} | {{{Команда}}} }}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        targets = {row["name"]: row["wikidataTarget"]["number"] for row in card["rows"] if "wikidataTarget" in row}
        self.assertEqual(targets, {"Игры": 18, "Очки": 19})
        self.assertEqual(next(row for row in card["rows"] if row["name"] == "Очки")["aliases"], ["Баллы"])
        self.assertIn("Игры", card["cfup"]["expected"])

    def test_source_edits_preserve_comments_tags_and_unrelated_arguments(self):
        raw = ("<!-- Заголовок 📝 -->\n{{Карточка\n"
               "<includeonly>|метка1      = Студия\n"
               "|текст1      = {{Обёртка|{{{студия|}}}|викиданные1=внутреннее}}<!-- примечание -->"
               "</includeonly>\n\n"
               "|метка2      = Награда\n"
               "|текст2      = <includeonly>{{{награда|}}}<nowiki>!</nowiki></includeonly>\n"
               "|викиданные2 = <!-- заполнить -->\n"
               "}}<noinclude>{{Карточка|текст1=образец}}</noinclude>")
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        edits = {row["name"]: row["wikidataTarget"]["edit"] for row in card["rows"]}
        studio, award = edits["студия"], edits["награда"]
        self.assertEqual(studio["blockBefore"] + "P272" + studio["blockAfter"],
                         ("|метка1      = Студия\n"
                          "|текст1      = {{Обёртка|{{{студия|}}}|викиданные1=внутреннее}}<!-- примечание -->\n"
                          "|викиданные1 = P272"))
        self.assertEqual(award["blockBefore"] + "P166" + award["blockAfter"],
                         ("|метка2      = Награда\n"
                          "|текст2      = <includeonly>{{{награда|}}}<nowiki>!</nowiki></includeonly>\n"
                          "|викиданные2 = P166 <!-- заполнить -->"))
        updated = raw
        for edit, pid in ((award, "P166"), (studio, "P272")):
            at = edit["at"]
            updated = updated[:at] + edit["prefix"] + pid + edit["suffix"] + updated[at:]
        self.assertEqual(updated, raw.replace("примечание --></includeonly>", "примечание -->\n|викиданные1 = P272</includeonly>")
                         .replace("= <!-- заполнить", "= P166 <!-- заполнить"))
        patched = analyze(updated, {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual([(row["name"], row["properties"][0]["id"]) for row in patched["rows"]],
                         [("студия", "P272"), ("награда", "P166")])

    def test_source_edit_keeps_inline_fields_inline_and_preserves_crlf(self):
        for raw, anchor, insertion in (
                ("{{Карточка|текст1={{{имя|}}}}}", "{{{имя|}}}", "|викиданные1=P1476"),
                ("{{Карточка\r\n  | текст1      = {{{имя|}}}\r\n}}", "{{{имя|}}}", "\r\n  | викиданные1 = P1476")):
            with self.subTest(raw=raw):
                row, = analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"]
                edit = row["wikidataTarget"]["edit"]
                self.assertEqual(edit["at"], raw.index(anchor) + len(anchor))
                self.assertEqual(edit["prefix"] + "P1476" + edit["suffix"], insertion)

    def test_date_helpers_use_their_first_argument_for_the_field(self):
        raw = """{{Карточка
        | метка1 = Дата рождения
        | текст1 = {{wikidata/p569|{{{дата рождения|{{{др|}}}}}}|{{{дата смерти|}}}}}
        | метка2 = Место рождения
        | текст2 = {{{место рождения|}}}
        | метка3 = Дата смерти
        | текст3 = {{wikidata/p570|{{{дата смерти|}}}|{{{дата рождения|}}}}}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        birth, place, death = card["rows"]
        self.assertEqual([birth["name"], place["name"], death["name"]], ["дата рождения", "место рождения", "дата смерти"])
        self.assertEqual(birth["aliases"], ["др"])
        self.assertEqual(birth["fields"], [{"slot": "текст1", "heading": "Дата рождения"}])
        self.assertEqual(death["fields"], [{"slot": "текст3", "heading": "Дата смерти"}])
        self.assertEqual([prop["id"] for prop in birth["properties"]], ["P569"])
        self.assertEqual([prop["id"] for prop in death["properties"]], ["P570"])

    def test_fallbacks_independent_inputs_and_property_selectors(self):
        raw = """{{Инфобокс
        | вверху = {{Карточка/название|{{{название|}}}}}
        <includeonly>| метка1 = Тип | текст1 = {{{тип|{{{вид|}}}}}}
        | викиданные1 = p31[P642:Q1]</includeonly>
        | метка2 = Размеры
        | текст2 = {{Separated entries|{{ВД|P2043|{{{длина|}}}}}|{{Wikidata|P2049|{{{ширина|}}}}}}}
        | текст3 = {{{масса|}}}{{{вес|}}}
        | викиданные3 = {{#if:{{{вес|}}}||p2067}}
        | внизу = {{карточка/Викисклад}}
        }}<noinclude>{{пример|{{{ложный|}}}}}</noinclude>"""
        card = analyze(raw, {"Карточка", "Инфобокс"}, {"Викиданные", "ВД", "Wikidata"}, {"Карточка/Викисклад": ["P373"]})
        rows = {row["name"]: row for row in card["rows"] if row["name"] is not None}
        self.assertTrue(card["supported"])
        self.assertEqual(rows["тип"]["aliases"], ["вид"])
        self.assertEqual(rows["тип"]["properties"][0]["id"], "P31")
        self.assertEqual(rows["тип"]["properties"][0]["selector"], "p31[P642:Q1]")
        self.assertEqual(rows["длина"]["properties"][0]["id"], "P2043")
        self.assertEqual(rows["ширина"]["properties"][0]["id"], "P2049")
        self.assertEqual(rows["масса"]["aliases"], [])
        self.assertEqual(rows["вес"]["aliases"], [])
        self.assertEqual([prop["id"] for row in card["rows"] if row["name"] is None for prop in row["properties"]], ["P2067", "P373"])
        self.assertNotIn("ложный", card["inputs"])

    def test_plural_and_number_switch_group_the_two_names_in_label_order(self):
        raw = """{{Карточка
        | метка4 = {{wikidata plural switch|P17|{{{страна|{{{страны|}}}}}}|Страна|Страны|from={{{from|}}}}}
        | текст4 = {{проверка значения||{{{страны|}}}|{{{страна|}}}}}
        | викиданные4 = P17
        }}"""
        for text in (raw, raw.replace("проверка значения", "Wikidata_number_switch"),
                     raw.replace("{{{страна|{{{страны|}}}}}}", "{{{страна|}}}{{{страны|}}}")):
            with self.subTest(text=text):
                card = analyze(text, {"Карточка"}, {"Wikidata"}, {})
                rows = [row for row in card["rows"] if row["name"] != "from"]
                row, = rows
                self.assertEqual(row["name"], "страна")
                self.assertEqual(row["aliases"], ["страны"])
                self.assertEqual(row["fields"], [{"slot": "текст4", "heading": "Страна / Страны"}])
                self.assertTrue(row["numberSwitch"])
                self.assertTrue(row["properties"][0]["numberSwitch"])
                self.assertEqual([prop["id"] for prop in row["properties"]], ["P17"])
        unrelated = analyze(raw.replace("проверка значения", "Другой шаблон"), {"Карточка"}, {"Wikidata"}, {})
        main = next(row for row in unrelated["rows"] if row["name"] == "страна")
        self.assertTrue(main["numberSwitch"])
        self.assertEqual(main["aliases"], [])
        self.assertEqual(main["fields"][0]["heading"], "Страна / Страны")

    def test_gender_switch_extracts_caption_variants_without_using_the_condition(self):
        raw = """{{Карточка
        |метка2 = {{wikidata gender switch|{{{пол|}}}|Родилась|Родился|Дата и место рождения}}
        |текст2 = {{Wikidata|P19|{{{место рождения|}}}}}
        }}"""
        rows = {row["name"]: row for row in analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"]}
        row = rows["место рождения"]
        self.assertEqual(row["properties"][0]["heading"], "Родилась / Родился / Дата и место рождения")
        self.assertTrue(row["genderSwitch"])
        self.assertTrue(row["properties"][0]["genderSwitch"])
        self.assertNotIn("numberSwitch", row)
        self.assertNotIn("genderSwitch", rows["пол"])

    def test_plural_switch_keeps_branch_aliases_and_linked_headings(self):
        raw = """{{Карточка
        |метка3 = {{wikidata plural switch|p178|{{проверка значения||{{{разработчики|{{{developers|}}}}}}|{{{разработчик|{{{developer|}}}}}}}}|Разработчик|Разработчики|from={{{from|}}}}}
        |текст3 = {{проверка значения||{{{разработчики|{{{developers|}}}}}}|{{{разработчик|{{{developer|}}}}}}}}
        |викиданные3 = p178
        |метка25 = [[Локализация компьютерной игры|{{wikidata plural switch|P407|{{{язык|{{{язык интерфейса|{{{языки интерфейса|}}}}}}}}}|Язык|Языки|from={{{from|}}}}}]]
        |текст25 = {{проверка значения||{{{языки интерфейса|}}}|{{{язык|{{{язык интерфейса|}}}}}}}}
        |викиданные25 = P407
        |метка27 = [[Системные требования|Системные<br>требования]]
        |текст27 = {{{системные требования|}}}
        }}"""
        rows = [row for row in analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"] if row["name"] != "from"]
        developer, language, requirements = rows
        self.assertEqual((developer["name"], developer["aliases"]), ("разработчик", ["developer", "разработчики", "developers"]))
        self.assertEqual((language["name"], language["aliases"]), ("язык", ["язык интерфейса", "языки интерфейса"]))
        for row, pid, heading in ((developer, "P178", "Разработчик / Разработчики"), (language, "P407", "Язык / Языки")):
            self.assertTrue(row["numberSwitch"])
            self.assertEqual([(prop["id"], prop["heading"]) for prop in row["properties"]], [(pid, heading)])
        self.assertEqual(requirements["fields"][0]["heading"], "Системные требования")

    def test_new_field_anchor_preserves_numbering_and_leaves_the_footer_in_place(self):
        raw = "{{Карточка\r\n  | текст1      = {{{имя|}}}\r\n  | викиданные1 = P1476\r\n  | внизу2     = Подвал\r\n}}"
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual(card["newFieldAnchor"], {
            "at": raw.index("\r\n  | внизу"), "nextNumber": 3, "newline": "\r\n",
            "linePrefix": "  ", "indent": " ", "column": 12,
        })
        self.assertNotIn("newFieldAnchor", analyze(raw + raw, {"Карточка"}, {"Wikidata"}, {}))

    def test_new_field_rows_point_to_outer_numbered_keys_in_render_order(self):
        raw = ("{{Карточка\n|блок12 = {{Пример|метка1=Не трогать}}\n|метка9 = [[Девять]]\n"
               "|текст9 = {{{девять|}}}\n|стиль_метки9 = color:red\n|внизу2 = Подвал\n}}")
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        row, block = card["newFieldRows"]
        self.assertEqual((row["number"], row["label"], row["before"]), (9, "Девять", raw.index("|метка9")))
        self.assertEqual((block["number"], block["before"]), (12, raw.index("|блок12")))
        self.assertEqual([raw[at - 1:at + 2] for at, _ in row["keys"]], ["а9 ", "т9 ", "и9 "])
        self.assertEqual(len(block["keys"]), 1)

    def test_wikidata_draft_aligns_equals_signs_when_existing_padding_is_short(self):
        raw = "{{Карточка\n|метка4 = Заголовок\n|текст4 = {{{значение|}}}\n}}"
        row, = analyze(raw, {"Карточка"}, {"Wikidata"}, {})["rows"]
        edit = row["wikidataTarget"]["edit"]
        block = edit["blockBefore"] + "P1"
        self.assertEqual(len({line.index("=") for line in block.splitlines()}), 1)
        updated = raw
        inserts = [*edit["padding"], (edit["at"], edit["prefix"] + "P1")]
        for pos, value in sorted(inserts, reverse=True):
            updated = updated[:pos] + value + updated[pos:]
        self.assertIn(block, updated)

    def test_property_bindings_preserve_the_slot_and_its_heading_separately(self):
        raw = """{{Карточка
        | метка1 = {{#if:{{{годы|}}}||Дата создания}}
        | текст1 = {{wikidata|P571|{{{дата создания|}}}}}
        | текст2 = {{wikidata|P571|{{{дата создания|}}}}}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        row = next(row for row in card["rows"] if row["name"] == "дата создания")
        self.assertEqual(row["fields"], [{"slot": "текст1", "heading": "Дата создания"}, {"slot": "текст2", "heading": ""}])
        self.assertEqual([(prop["id"], prop["field"], prop["heading"]) for prop in row["properties"]],
                         [("P571", "текст1", "Дата создания"), ("P571", "текст2", "")])

    def test_cfup_reports_each_extra_copy_and_keeps_one_name_in_snippet(self):
        raw = """{{Карточка|текст1={{{издатели|{{{publisher|}}}}}}}}
        {{#invoke:check for unknown parameters|check|publisher|издатели|publisher|издатели|publisher}}"""
        check = analyze(raw, {"Карточка"}, {"Wikidata"}, {})["cfup"]
        self.assertEqual(check["calls"][0]["duplicates"], ["publisher", "publisher", "издатели"])
        self.assertEqual(check["snippet"], "| publisher | издатели")

    def test_cfup_uses_effective_positions_and_preserves_settings(self):
        raw = """{{Карточка|вверху={{{Название|}}}|from={{{from|}}}|текст1={{{Размер2|}}}|текст2={{{ещё|}}}}}
        {{#invoke:check for unknown parameters|check|1=будет заменён|Название|from|from|6=лишний|7=1
        |regexp1=Размер%d+|showblankpositional=1}}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        call = card["cfup"]["calls"][0]
        self.assertEqual(call["missing"], ["ещё"])
        self.assertEqual(call["extra"], ["1", "лишний"])
        self.assertEqual(call["duplicates"], ["from"])
        self.assertEqual(call["settings"]["showblankpositional"], "1")
        self.assertEqual(card["cfup"]["snippet"], "| ещё | Название | Размер2 | from")
        self.assertEqual(card["example"], "{{Пример с именами параметров | Название | Размер2 | ещё }}")

    def test_first_position_used_only_by_common_checks_is_excluded(self):
        for helper in ("Антропогеокарточки/Общие проверки", "КИ:Общие_проверки", "Шаблон:Общие проверки"):
            with self.subTest(helper=helper):
                raw = ("{{Карточка|текст1={{{имя|}}}}}<!-- -->"
                       "{{" + helper + "|1={{{1|{{{запасной|}}}}}}}}"
                       "<noinclude>{{{1|}}}</noinclude>"
                       "{{#invoke:check for unknown parameters|check|1=имя|2=1|3=1|запасной|showblankpositional=1}}")
                card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
                self.assertTrue(card["patrolOnlyPosition"])
                self.assertEqual(card["inputs"], ["имя", "запасной"])
                self.assertEqual([row["name"] for row in card["rows"]], ["имя", "запасной"])
                self.assertEqual(card["exampleNames"], ["имя", "запасной"])
                self.assertEqual(card["cfup"]["snippet"], "| запасной | имя")
                call = card["cfup"]["calls"][0]
                self.assertEqual(call["known"], ["запасной"])
                self.assertEqual(call["missing"], ["имя"])
                self.assertEqual(call["extra"], [])
                self.assertEqual(call["duplicates"], [])
                self.assertEqual(call["settings"], {"showblankpositional": "1"})

    def test_first_position_used_as_card_data_is_kept(self):
        for extra in ("", "{{Музыка:Общие проверки|{{{1|}}}}}"):
            with self.subTest(extra=extra):
                raw = ("{{Карточка|текст1={{{1|}}}|текст2={{{2|}}}}}" + extra
                       + "{{#invoke:check for unknown parameters|check|1=1|2=2}}")
                card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
                self.assertFalse(card["patrolOnlyPosition"])
                self.assertEqual(card["inputs"], ["1", "2"])
                self.assertEqual([row["name"] for row in card["rows"]], ["1", "2"])
                self.assertEqual(card["exampleNames"], ["1", "2"])
                self.assertEqual(card["cfup"]["snippet"], "| 1 | 2")
                self.assertEqual(card["cfup"]["calls"][0]["extra"], [])

    def test_coordinate_options_are_excluded_from_example_and_property_matching(self):
        raw = """{{Карточка
        |текст1={{{lat_deg|}}}
        |текст2={{{имя|{{{region|}}}}}}
        |текст3={{{CoordScale|}}}
        |текст4={{{nocoord|}}}
        |внизу={{{nocatcoord|}}}
        }}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual(card["coordinateOptions"], ["lat_deg", "region", "CoordScale", "nocatcoord"])
        self.assertEqual(card["exampleNames"], ["имя", "nocoord"])
        self.assertEqual(card["cfup"]["expected"], ["CoordScale", "lat_deg", "nocatcoord", "region", "имя", "nocoord"])
        self.assertEqual([row["name"] for row in card["rows"] if row.get("wikidataTarget")], ["имя"])

    def test_service_parameters_follow_regular_parameters(self):
        raw = "{{Карточка|вверху={{{nocoord|}}} {{{nocat|}}} {{{from|}}} {{{имя|}}} {{{Викисклад|}}} {{{викисклад|}}}}}"
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        expected = ["имя", "Викисклад", "викисклад", "from", "nocat", "nocoord"]
        self.assertEqual([row["name"] for row in card["rows"]], expected)
        self.assertEqual(card["inputs"], expected)
        self.assertEqual(card["cfup"]["expected"], ["Викисклад", "викисклад", "имя", "from", "nocat", "nocoord"])
        self.assertEqual(card["example"], "{{Пример с именами параметров | имя | nocoord }}")
        self.assertEqual(card["exampleNames"], ["имя", "nocoord"])
        self.assertEqual(card["exampleExclude"],
                         ("Викисклад", "викисклад", "автооформление заголовка", *COORDINATE_OPTIONS, "from", "nocat"))
        self.assertEqual(card["coordinateOptions"], [])

    def test_heading_options_are_excluded_only_from_property_matching(self):
        raw = """{{Карточка
|вверху={{{название|}}}
|текст1={{{заголовок|}}}
|текст2={{{автооформление заголовка|}}}
|текст3={{{оригинальное название|}}}
}}"""
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertEqual({row["name"] for row in card["rows"] if row.get("headingOption")},
                         {"название", "заголовок", "автооформление заголовка"})
        self.assertEqual([row["name"] for row in card["rows"] if row.get("wikidataTarget")], ["оригинальное название"])
        self.assertEqual(card["exampleNames"], ["название", "заголовок", "оригинальное название"])
        self.assertCountEqual(card["cfup"]["expected"], card["inputs"])

    def test_example_excludes_the_heading_format_option(self):
        raw = "{{Карточка|вверху={{{название|}}}|заголовок={{{автооформление заголовка|}}}}}"
        card = analyze(raw, {"Карточка"}, {"Wikidata"}, {})
        self.assertIn("автооформление заголовка", card["inputs"])
        self.assertIn("автооформление заголовка", card["cfup"]["expected"])
        self.assertEqual(card["exampleNames"], ["название"])

    def test_cfup_explains_lua_limit_and_marks_only_uncertain_names(self):
        template = ("{{Карточка|текст1={{{имя|}}}}}{{#invoke:CategoryForProfession|mainFunction}}"
                    "{{#invoke:check for unknown parameters|check|имя%s}}")
        card = analyze(template % "", {"Карточка"}, {"Wikidata"}, {})
        self.assertTrue(card["uncertain"])
        self.assertIn("CategoryForProfession.mainFunction", card["cfup"]["sourceNotes"][0])
        self.assertFalse(card["cfup"]["calls"][0]["uncertain"])
        card = analyze(template % "|модульное имя", {"Карточка"}, {"Wikidata"}, {})
        call = card["cfup"]["calls"][0]
        self.assertEqual(call["unverified"], ["модульное имя"])
        self.assertEqual(call["extra"], [])
        self.assertTrue(call["notes"])

    def test_lua_patterns_mark_unhandled_cases(self):
        self.assertTrue(lua_pattern_matches("[A-F%d]+", "AB23"))
        self.assertFalse(lua_pattern_matches("[A-F%d]+", "AZ23"))
        self.assertIsNone(lua_pattern_matches("%b()", "(x)"))

    def test_template_data_keeps_source_representation(self):
        raw = '<templatedata>{"params":{"б":{"inherits":"а"},"а":{"description":{"ru":"Да","en":"Yes"}}}}</templatedata>'
        td, = extract_td({"title": "Шаблон:Тест/doc", "revision": 1, "url": "url", "text": raw})
        self.assertEqual(list(td["data"]["params"]), ["б", "а"])
        self.assertEqual(td["data"]["params"]["б"]["inherits"], "а")
        self.assertEqual(td["wikitext"], raw)

    @patch("kartoteka.wiki.sources")
    def test_template_data_counts_published_example_parameters(self, sources):
        source = {"title": "Шаблон:Тест", "revision": 1, "url": "url",
                  "text": '<templatedata>{"params":{"а":{}}}</templatedata>'}
        sources.return_value = [{"text": "<!--{{Пример с именами параметров|скрыт}}--> "
                                "{{Пример_с_именами_параметров|а|б<!-- примечание -->|1=в|в| |nocat=1}} "
                                "{{Пример с именами параметров|б|{{{динамический|}}}}}"}]
        result = template_data(source, {})
        self.assertEqual(result["exampleParameterCount"], 2)
        self.assertEqual(result["publishedExample"], {"names": ["в", "б"], "dynamic": True})
        sources.return_value = []
        result = template_data(source, {})
        self.assertIsNone(result["exampleParameterCount"])
        self.assertIsNone(result["publishedExample"])

    def test_inferred_parameters_allow_new_template_data(self):
        source = {"title": "Шаблон:Телескоп", "revision": 1, "url": "url", "text": "{{doc}}"}
        docs = [{"title": "Шаблон:Телескоп/doc", "revision": 2, "url": "doc",
                 "text": "{{Пример с именами параметров|Название}}"}]
        response = {"pages": {"1": {"title": source["title"], "notemplatedata": True, "params": {"Название": []}}}}
        with patch("kartoteka.wiki.sources", return_value=docs), patch("kartoteka.wiki.api", return_value=response):
            result = template_data(source, {"Название": [], "Размер": ["Диаметр"]})
        self.assertTrue(result["new"])
        self.assertEqual(result["title"], docs[0]["title"])
        self.assertEqual(result["data"]["params"], {"Название": {}, "Размер": {"aliases": ["Диаметр"]}})
        self.assertEqual(result["publishedExample"]["names"], ["Название"])

    def test_published_template_data_without_a_known_source_is_not_replaced(self):
        source = {"title": "Шаблон:Тест", "revision": 1, "url": "url", "text": "{{doc}}"}
        response = {"pages": {"1": {"title": source["title"], "params": {}}}}
        with patch("kartoteka.wiki.sources", return_value=[]), patch("kartoteka.wiki.api", return_value=response):
            with self.assertRaisesRegex(WikiError, "TemplateData подключено"):
                template_data(source, {"Название": []})


class Scan(unittest.TestCase):
    @patch("kartoteka.wiki.paginated")
    @patch("kartoteka.wiki.property_counts", side_effect=lambda ids: ({"P1": len(ids)}, "query-next.wikidata.org"))
    def test_resume_keeps_counted_prefix_through_later_batch_boundaries(self, counts, pages):
        from kartoteka.wiki import scan

        qids = [f"Q{number}" for number in range(1, 2102)]
        saved = []
        result = scan({"title": "Шаблон:Тест", "redirects": []}, lambda state: None, get_property_index=lambda: {},
                      resume={"articles": len(qids), "withoutItem": 0, "qids": qids, "completed": 250,
                              "counts": {"P1": 250}, "sources": ["qlever.dev"]},
                      save=lambda record: saved.append(record["completed"]))
        pages.assert_not_called()
        self.assertEqual([len(call.args[0]) for call in counts.call_args_list], [750, 1000, 101])
        self.assertEqual(saved, [1000, 2000, 2101])
        self.assertEqual(result["properties"], [{"id": "P1", "items": 2101}])

    @patch("kartoteka.wiki.api")
    def test_claims_fallback_counts_only_best_rank_once_per_item(self, api):
        from kartoteka.wiki import property_counts_from_claims

        def claim(rank, kind):
            return {"rank": rank, "mainsnak": {"snaktype": kind}}

        api.return_value = {"entities": {"Q1": {"claims": {
            "P1": [claim("normal", "value"), claim("preferred", "novalue")],
            "P2": [claim("deprecated", "value")],
            "P3": [claim("normal", "value"), claim("normal", "somevalue")]}}, "Q2": {"missing": ""}}}
        self.assertEqual(property_counts_from_claims(["Q1", "Q2"]), ({"P3": 1}, "www.wikidata.org"))

    @patch("kartoteka.wiki.get_json")
    def test_property_index_groups_media_ratings_and_prefers_russian_terms(self, request):
        def binding(pid, kind, **values):
            values = {"property": f"http://www.wikidata.org/entity/{pid}", "type": f"http://wikiba.se/ontology#{kind}", **values}
            return {key: {"value": value} for key, value in values.items()}

        rating = binding("P1657", "WikibaseItem", label="MPAA rating", description="US rating")
        external = binding("P646", "ExternalId", label="Freebase ID")
        request.side_effect = [{"results": {"bindings": rows}} for rows in (
            [rating, external], [binding("P1657", "WikibaseItem", alias="MPA rating")],
            [binding("P1657", "WikibaseItem", label="рейтинг MPAA"), external],
            [binding("P1657", "WikibaseItem", alias="возрастной рейтинг США")], [rating],
        )]
        index = fetch_properties()
        self.assertEqual(index["P1657"], {"label": "рейтинг MPAA", "description": "US rating",
                                         "type": "wikibase-item", "mediaRating": True,
                                         "labels": {"en": "MPAA rating", "ru": "рейтинг MPAA"},
                                         "aliases": {"en": ["MPA rating"], "ru": ["возрастной рейтинг США"]}})
        self.assertEqual(index["P646"]["type"], "external-id")
        self.assertNotIn("mediaRating", index["P646"])
        ranked = list(property_details({"P1657": 2, "P646": 4}, index))
        self.assertEqual([row["id"] for row in ranked], ["P646", "P1657"])
        self.assertTrue(ranked[1]["mediaRating"])
        self.assertIn("wd:Q24716199", request.call_args.args[1]["query"])

    @patch("kartoteka.wiki.api")
    def test_property_details_preserve_rank_and_reads_localized_metadata(self, api):
        api.return_value = {"entities": {
            "P2067": {"labels": {"ru": {"value": "масса"}, "en": {"value": "mass"}},
                      "descriptions": {"ru": {"value": "физическая величина"}}, "datatype": "quantity"},
            "P31": {"labels": {"en": {"value": "instance of"}}, "datatype": "wikibase-item"},
        }}
        details = list(property_details({"P31": 3, "P2067": 7}))
        self.assertEqual(api.call_args.kwargs["ids"], "P2067|P31")
        self.assertEqual([row["label"] for row in details], ["масса", "instance of"])
        self.assertEqual([row["description"] for row in details], ["физическая величина", ""])
        self.assertEqual([row["items"] for row in details], [7, 3])

    @patch("kartoteka.wiki.property_details", side_effect=lambda counts, _index: [{"id": key, "items": value} for key, value in counts.items()])
    @patch("kartoteka.wiki.property_counts", side_effect=lambda items: ({"P1": len(items)}, "qlever.dev"))
    @patch("kartoteka.wiki.paginated")
    def test_deduplicates_articles_and_qids_and_sums_disjoint_batches(self, pages, counts, _labels):
        pages.side_effect = [
            [[{"pageid": n, "pageprops": {"wikibase_item": f"Q{n}"}} for n in range(1, 1002)]],
            [[{"pageid": 1}, {"pageid": 1002, "pageprops": {"wikibase_item": "Q1"}}, {"pageid": 1003}]],
        ]
        progress = []
        result = scan({"title": "Шаблон:Тест", "redirects": ["Шаблон:Псевдоним"]}, progress.append, article_total=980)
        self.assertEqual([len(call.args[0]) for call in counts.call_args_list], [1000, 1])
        self.assertEqual(result, {"articles": 1003, "withoutItem": 1, "items": 1001,
                                  "properties": [{"id": "P1", "items": 1001}], "sources": ["qlever.dev"]})
        self.assertEqual(progress[-1], {"stage": "labels", "completed": 0, "properties": 1})
        article_progress = [entry for entry in progress if entry["stage"] == "articles"]
        self.assertEqual(article_progress[0], {"stage": "articles", "articles": 0, "total": 980})
        self.assertEqual(article_progress[-1], {"stage": "articles", "articles": 1003, "total": 1003})

    @patch("kartoteka.wiki.property_details", side_effect=lambda counts, _index: [{"id": "P1", "items": counts["P1"]}])
    @patch("kartoteka.wiki.property_counts")
    @patch("kartoteka.wiki.paginated")
    def test_scan_splits_a_failed_batch_without_counting_items_twice(self, pages, counts, details):
        from kartoteka.wiki import WikiError

        pages.return_value = iter([[{"pageid": i, "pageprops": {"wikibase_item": f"Q{i}"}} for i in range(1, 201)]])
        counts.side_effect = [WikiError("timeout"), ({"P1": 4}, "qlever.dev"), ({"P1": 7}, "qlever.dev")]
        progress = []
        result = scan({"title": "Шаблон:Тест", "redirects": []}, progress.append)
        self.assertEqual(result["properties"], [{"id": "P1", "items": 11}])
        left, right = [call.args[0] for call in counts.call_args_list[1:]]
        self.assertEqual(set(left) | set(right), set(counts.call_args_list[0].args[0]))
        self.assertFalse(set(left) & set(right))
        self.assertEqual([state["completed"] for state in progress if state["stage"] == "properties"], [0, 0, 100])


class Catalog(unittest.TestCase):
    @patch("kartoteka.wiki.api")
    def test_lists_category_members_and_follows_continuation(self, api):
        api.side_effect = [
            {"continue": {"continue": "-||", "cmcontinue": "first"},
             "query": {"categorymembers": [{"title": "Шаблон:Драгоценный камень"}]}},
            {"query": {"categorymembers": [{"title": "Шаблон:Персона"}]}},
        ]
        self.assertEqual(fetch_card_catalog()["titles"], ["Драгоценный камень", "Персона"])
        self.assertEqual(api.call_args_list[0].kwargs["cmtitle"], CARD_CATEGORY)
        self.assertEqual(api.call_args_list[0].kwargs["cmnamespace"], 10)
        self.assertEqual(api.call_args_list[1].kwargs["cmcontinue"], "first")


if __name__ == "__main__":
    unittest.main()
