"""Шаблон SMTP egress: языки отличаются только текстом, тревоги ждут триггер агента, обнаружение разбирает список целей."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "template"
VERSIONS = {"ru": "windows_smtp_egress.yaml", "en": "windows_smtp_egress_en.yaml"}
NAME = "Windows SMTP egress by Zabbix agent active"
AGENT_TRIGGER = "Windows: Zabbix agent is not available"
AGENT_EXPR = "nodata(/Windows by Zabbix agent active/agent.ping,{$AGENT.NODATA_TIMEOUT})=1"
AGENT_NODATA_TIMEOUT = 30 * 60  # {$AGENT.NODATA_TIMEOUT} шаблона Windows by Zabbix agent active
# Ключи без параметров, которые уже есть в Windows by Zabbix agent active: ключ на хосте уникален.
WINDOWS_KEYS = {"agent.hostname", "agent.ping", "agent.version", "system.localtime", "system.uptime"}
FILTER = '//net.tcp.service[smtp,*,25]?[tag="component:smtp-egress"]'


def _seconds(value: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([smhd]?)", value).groups()  # type: ignore[union-attr]
    return int(number) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


def _export(lang: str) -> dict:
    return yaml.safe_load((TEMPLATE_DIR / VERSIONS[lang]).read_text(encoding="utf-8"))["zabbix_export"]


def _template(lang: str) -> dict:
    return _export(lang)["templates"][0]


def _items(tpl: dict) -> dict:
    return {item["key"]: item for item in tpl["items"]}


def _triggers(tpl: dict, lang: str = "ru") -> list:
    """Триггеры одного элемента лежат под ним, триггеры на нескольких элементах — в zabbix_export.triggers."""
    return [t for item in tpl["items"] for t in item.get("triggers", [])] + _export(lang).get("triggers", [])


def _macros(tpl: dict) -> dict:
    return {m["macro"]: m["value"] for m in tpl["macros"]}


def _without_texts(node):
    """Экспорт без переводимых текстов: описаний, имён элементов, правил, триггеров, value map и оперативных данных."""
    if isinstance(node, dict):
        translated = "key" in node or "priority" in node or "mappings" in node
        return {k: _without_texts(v) for k, v in node.items()
                if k not in ("description", "event_name", "opdata", "newvalue")
                and not (k == "name" and translated)
                and not (k == "valuemap")}
    if isinstance(node, list):
        return [_without_texts(v) for v in node]
    return node


def _discover(targets) -> dict:
    """Исполняет JS правила обнаружения в node так, как его вызывает Zabbix: value — JSON параметров."""
    js = _template("ru")["discovery_rules"][0]["params"]
    runner = "var f = new Function('value', process.argv[1]); try { process.stdout.write(JSON.stringify({ok: JSON.parse(f(process.argv[2]))})); } catch (e) { process.stdout.write(JSON.stringify({error: String(e)})); }"
    out = subprocess.run(["node", "-e", runner, js, json.dumps({"targets": targets})],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


class LanguageTests(unittest.TestCase):
    def test_versions_differ_only_in_texts(self):
        # Общие UUID, ключи, выражения и макросы: импорт любой версии обновляет установленный шаблон на месте.
        self.assertEqual(_without_texts(_export("ru")), _without_texts(_export("en")))
        self.assertNotEqual(_template("ru")["description"], _template("en")["description"])

    def test_dependency_names_match_across_versions(self):
        # Имя триггера агента — стоковое и одинаковое в обеих версиях.
        for lang in VERSIONS:
            for t in _triggers(_template(lang), lang):
                self.assertEqual(t["dependencies"], [{"name": AGENT_TRIGGER, "expression": AGENT_EXPR}])

    def test_russian_version_names_are_russian(self):
        tpl = _template("ru")
        names = [i["name"] for i in tpl["items"]] + [t["name"] for t in _triggers(tpl)]
        names += [r["name"] for r in tpl["discovery_rules"]]
        names += [p["name"] for r in tpl["discovery_rules"] for p in r["item_prototypes"]]
        self.assertFalse([n for n in names if not re.search("[а-яё]", n, re.I)])

    def test_english_version_has_no_russian_text(self):
        en = (TEMPLATE_DIR / VERSIONS["en"]).read_text(encoding="utf-8")
        self.assertFalse([line for line in en.splitlines() if re.search("[а-яё]", line, re.I)])


class BehaviourTests(unittest.TestCase):
    def setUp(self):
        self.tpl = _template("ru")
        self.items = _items(self.tpl)
        self.triggers = {t["priority"] + ":" + t["expression"]: t for t in _triggers(self.tpl)}

    def test_template_name_and_export_version(self):
        self.assertEqual(_export("ru")["version"], "8.0")
        self.assertEqual((self.tpl["template"], self.tpl["name"]), (NAME, NAME))
        self.assertIn("Repo:    https://github.com/IT-for-Prof/zabbix-smtp-egress", self.tpl["description"])

    def test_no_key_clashes_with_windows_template(self):
        keys = set(self.items) | {r["key"] for r in self.tpl["discovery_rules"]}
        self.assertFalse(keys & WINDOWS_KEYS)

    def test_counts_use_count_not_sum(self):
        # sum() по пустому набору — ошибка и неподдерживаемый элемент, count() — 0 (Zabbix 8.0, zbxeval/execute.c).
        self.assertEqual(self.items["smtp.egress.answered"]["params"],
                         f'count(last_foreach({FILTER},{{$SMTP.EGRESS.PERIOD}}),"eq",1)')
        self.assertEqual(self.items["smtp.egress.reporting"]["params"], f"count(last_foreach({FILTER},{{$SMTP.EGRESS.PERIOD}}))")
        self.assertEqual(self.items["smtp.egress.total"]["params"], f"count(exists_foreach({FILTER}))")
        for item in self.items.values():
            self.assertNotIn("sum(", item["params"])

    def test_no_egress_needs_no_answers_while_probes_report(self):
        (t,) = [t for t in _triggers(self.tpl) if t["priority"] == "AVERAGE"]
        self.assertEqual(t["expression"],
                         f"max(/{NAME}/smtp.egress.answered,{{$SMTP.EGRESS.PERIOD}})=0 and min(/{NAME}/smtp.egress.reporting,{{$SMTP.EGRESS.PERIOD}})>0")
        # min, а не last: после разрыва данных счётчики пишут нули, и с last одна неудачная проба открыла бы Average.
        self.assertEqual(t["opdata"].count("{ITEM.LASTVALUE"), 2)
        # Закрывается ответом цели, а не пропажей данных проб: иначе неподдерживаемые пробы гасят тревогу посреди сбоя.
        self.assertEqual((t["recovery_mode"], t["recovery_expression"]),
                         ("RECOVERY_EXPRESSION", f"last(/{NAME}/smtp.egress.answered)>0"))

    def test_multi_item_triggers_sit_at_export_level(self):
        # Так их выгружает сам Zabbix: под элементом импорт сочтёт их новыми и пересоздаст при каждом импорте.
        for item in self.tpl["items"]:
            for t in item.get("triggers", []):
                self.assertEqual(set(re.findall(r"/smtp\.egress\.[a-z]+", t["expression"])), {"/" + item["key"]})
        for t in _export("ru")["triggers"]:
            self.assertGreater(len(set(re.findall(r"/smtp\.egress\.[a-z]+", t["expression"]))), 1)

    def test_warnings_wait_for_a_full_window_of_history(self):
        # Сразу после привязки у счётчиков одно значение 0: без сдвига #1:now-окно Warning открылся бы на нём.
        warnings = [t["expression"] for t in _triggers(self.tpl) if t["priority"] == "WARNING"]
        self.assertEqual(len(warnings), 2)
        for expr in warnings:
            self.assertRegex(expr, r"last\(/[^)]+/smtp\.egress\.total,#1:now-\{\$SMTP\.EGRESS\.(NODATA|PERIOD)\}\)")

    def test_not_collected_window_outlasts_agent_timeout(self):
        # При упавшем агенте открывается только триггер агента: окно больше его таймаута и интервала проверки.
        proto = self.tpl["discovery_rules"][0]["item_prototypes"][0]
        window = _seconds(_macros(self.tpl)["{$SMTP.EGRESS.NODATA}"])
        self.assertGreater(window, AGENT_NODATA_TIMEOUT + _seconds(proto["delay"]))
        self.assertIn(f"last(/{NAME}/smtp.egress.total,#1:now-{{$SMTP.EGRESS.NODATA}})>0 and max(/{NAME}/smtp.egress.reporting,{{$SMTP.EGRESS.NODATA}})=0"
                      f" and min(/{NAME}/smtp.egress.agent,{{$SMTP.EGRESS.NODATA}})>0",
                      [t["expression"] for t in _triggers(self.tpl)])

    def test_agent_online_counts_agent_pings(self):
        # «Проверка не собирается» ждёт, пока агент на связи всё окно: иначе после простоя агента дольше окна она открывалась бы до первой пробы.
        self.assertEqual(self.items["smtp.egress.agent"]["params"], "count(//agent.ping,{$SMTP.EGRESS.PERIOD})")

    def test_period_covers_several_probe_cycles(self):
        proto = self.tpl["discovery_rules"][0]["item_prototypes"][0]
        self.assertGreaterEqual(_seconds(_macros(self.tpl)["{$SMTP.EGRESS.PERIOD}"]), 3 * _seconds(proto["delay"]))

    def test_discovery_rule_is_script_with_macro_as_parameter(self):
        # Макрос приходит параметром, а не в тексте JS: старые сервер и прокси кешируют скрипт с подставленными макросами (ZBX-25568).
        (rule,) = self.tpl["discovery_rules"]
        self.assertEqual(rule["type"], "SCRIPT")
        self.assertEqual(rule["parameters"], [{"name": "targets", "value": "{$SMTP.EGRESS.TARGETS}"}])
        self.assertNotIn("{$", re.sub(r"^\s*//.*$", "", rule["params"], flags=re.M))
        self.assertEqual((rule["lifetime_type"], rule["lifetime"], rule["enabled_lifetime_type"]),
                         ("DELETE_AFTER", "7d", "DISABLE_IMMEDIATELY"))

    def test_probe_prototype(self):
        (proto,) = self.tpl["discovery_rules"][0]["item_prototypes"]
        self.assertEqual((proto["type"], proto["key"], proto["timeout"]),
                         ("ZABBIX_ACTIVE", "net.tcp.service[smtp,{#TARGET},25]", "{$SMTP.EGRESS.TIMEOUT}"))
        self.assertIn({"tag": "component", "value": "smtp-egress"}, proto["tags"])
        self.assertLessEqual(_seconds(_macros(self.tpl)["{$SMTP.EGRESS.TIMEOUT}"]), 600)

    def test_default_targets_are_three_providers(self):
        targets = _macros(self.tpl)["{$SMTP.EGRESS.TARGETS}"].split(",")
        self.assertEqual(len({t.split(".")[-2] for t in targets}), 3)


@unittest.skipUnless(shutil.which("node"), "нужен node")
class DiscoveryScriptTests(unittest.TestCase):
    def test_lists_of_one_three_five(self):
        for raw, expected in [("a.example", ["a.example"]),
                              ("a.example,b.example,c.example", ["a.example", "b.example", "c.example"]),
                              ("a,b,c,d,e", ["a", "b", "c", "d", "e"])]:
            with self.subTest(raw=raw):
                self.assertEqual([r["{#TARGET}"] for r in _discover(raw)["ok"]], expected)

    def test_spaces_empties_case_and_duplicates(self):
        rows = _discover(" A.example , ,b.example,,a.example ")["ok"]
        self.assertEqual([r["{#TARGET}"] for r in rows], ["a.example", "b.example"])

    def test_ip_addresses(self):
        self.assertEqual([r["{#TARGET}"] for r in _discover("192.0.2.1,2001:db8::25")["ok"]], ["192.0.2.1", "2001:db8::25"])

    def test_empty_list_is_an_error(self):
        for raw in ["", ",,", " , "]:
            with self.subTest(raw=raw):
                self.assertIn("empty", _discover(raw)["error"])

    def test_name_that_would_break_the_key_is_an_error(self):
        for raw in ['mx.example"]', "mx example", "mx[1]"]:
            with self.subTest(raw=raw):
                self.assertIn("invalid target", _discover(raw)["error"])


if __name__ == "__main__":
    unittest.main()
