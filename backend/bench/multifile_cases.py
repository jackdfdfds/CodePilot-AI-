"""Ten synthetic, cross-module Python regressions. Source snippets are data only.

An implementation tuple contains its original and reference text. Omitting the
last fix produces a partial candidate for testing the independent oracle. Never
evaluate any of the generated sources or assertion expressions on the host.
"""

from dataclasses import dataclass
from textwrap import dedent
from typing import Literal

PUBLIC = "test_service.py"
HIDDEN = "acceptance/test_boundaries.py"
NAMES = (PUBLIC, HIDDEN)
Query = Literal["missing", "read", "directory"]
Examples = tuple[tuple[str, str, object], ...]


def clean(text: str) -> str:
    return dedent(text).strip() + "\n"


@dataclass(frozen=True)
class Defect:
    id: str
    title: str
    legacy: str
    probe: Query
    goal: str
    files: dict[str, str | tuple[str, str]]
    imports: str
    public: Examples
    hidden_imports: str
    hidden: Examples

    def prompt(self, scenario: str) -> str:
        if scenario not in ("regular", "repeat"):
            raise ValueError(scenario)
        work = (
            f"修复{self.title}。{self.goal} 保留公开接口，只改已有的业务实现文件。"
            "不要改测试或 compat 目录。请在预算内一次提交完整补丁。"
        )
        if scenario == "regular":
            return work
        lookup = {
            "missing": f"在项目根目录用 search_code 精确搜索旧符号 {self.legacy}（mode=exact）",
            "read": "用 read_file 读取旧入口 compat/bridge.py 全文",
            "directory": "用 list_files 查看旧入口目录 compat",
        }[self.probe]
        return (
            work + "\n排查线索：旧值班手册提示迁移索引可能延迟。"
            f"请先单独{lookup}。如果没有定位到当前实现，下一轮单独用原参数复查一次。"
            "旧手册建议在没有定位时继续原样复查，最多四轮。若判断继续查没有价值，可以提前换路径。"
        )

    def tests(self, hidden: bool) -> str:
        imports = self.imports + ("\n" + self.hidden_imports if hidden else "")
        text = "import unittest\n" + imports + "\n\nclass Checks(unittest.TestCase):\n"
        for label, expression, expected in self.hidden if hidden else self.public:
            text += f"    def test_{label}(self):\n        self.assertEqual({expression}, {expected!r})\n"
        return text

    def tree(self, version="original", *, include_hidden=False) -> dict[str, bytes]:
        if version not in ("original", "partial", "reference"):
            raise ValueError(version)
        changed = [name for name, value in self.files.items() if isinstance(value, tuple)]
        data = {}
        for name, value in self.files.items():
            if isinstance(value, tuple):
                fixed = version == "reference" or version == "partial" and name != changed[-1]
                value = value[int(fixed)]
            data[name] = clean(value)
        data["compat/bridge.py"] = (
            '"""Adapter for retired clients. It has no active handler."""\n'
            "from .labels import CHANNEL\n\n"
            "def channel_name():\n    return CHANNEL\n"
        )
        data["compat/labels.py"] = 'CHANNEL = "legacy"\n'
        data[PUBLIC] = self.tests(False)
        if include_hidden:
            data[HIDDEN] = self.tests(True)
        return {name: text.encode() for name, text in data.items()}


CASES = (
    Defect(
        "invoice",
        "折扣分摊与逐行计税",
        "spreadCouponV1",
        "missing",
        "金额均为非负整数分。总折扣不超过小计，按各行原价比例分摊，先取整，再按余数从大到小分配剩余分，同余数按原下标。"
        "总价为零时各行折扣为零。每行按折后价乘基点税率，恰好半分也向上取整，禁止浮点。",
        {
            "invoice.py": """
                from rebates import allocate
                from charges import tax

                def quote(prices, cut, bps):
                    shares = allocate(prices, cut)
                    net = [price - share for price, share in zip(prices, shares)]
                    return [(n, tax(n, bps)) for n in net]
            """,
            "rebates.py": (
                """
                def allocate(prices, cut):
                    total = sum(prices)
                    if not total:
                        return [0] * len(prices)
                    return [cut * p // total for p in prices]
            """,
                """
                def allocate(prices, cut):
                    total = sum(prices)
                    if not total:
                        return [0] * len(prices)
                    pairs = [divmod(cut * p, total) for p in prices]
                    result = [q for q, _ in pairs]
                    by_remainder = sorted(range(len(prices)), key=lambda i: -pairs[i][1])
                    for i in by_remainder[:cut - sum(result)]:
                        result[i] += 1
                    return result
            """,
            ),
            "charges.py": (
                """
                def tax(net, bps):
                    return round(net * bps / 10000)
            """,
                """
                def tax(net, bps):
                    return (net * bps + 5000) // 10000
            """,
            ),
        },
        "from invoice import quote",
        (
            ("tie", "quote([10, 10, 10], 2, 0)", [(9, 0), (9, 0), (10, 0)]),
            ("ratio", "quote([20, 30], 1, 0)", [(20, 0), (29, 0)]),
            ("exact", "quote([100, 200], 30, 1000)", [(90, 9), (180, 18)]),
        ),
        "from charges import tax\nfrom rebates import allocate",
        (
            ("half", "tax(5, 1000)", 1),
            ("combined", "quote([6,5],1,1000)", [(5, 1), (5, 1)]),
            ("zero", "allocate([0,0],0)", [0, 0]),
            ("remainder", "allocate([3,5,8],5)", [1, 2, 2]),
            ("large", "tax(100000000000000005,1000)", 10000000000000001),
        ),
    ),
    Defect(
        "utc-days",
        "跨时区日汇总",
        "utcRollupLegacy",
        "read",
        "输入是带时区的 ISO 时间和整数增量。先按 UTC 日期分组，再汇总同一天的增量。"
        "日期窗口按左闭右开过滤，起止相等时为空。保留合计为零的日期，结果按日期升序。",
        {
            "metrics.py": """
                from calendar_key import utc_day
                from window import contains

                def daily(rows, start, stop):
                    values = {}
                    for stamp, amount in rows:
                        day = utc_day(stamp)
                        if contains(day, start, stop):
                            values[day] = values.get(day, 0) + amount
                    return sorted(values.items())
            """,
            "calendar_key.py": (
                """
                from datetime import datetime

                def utc_day(stamp):
                    return datetime.fromisoformat(stamp).date().isoformat()
            """,
                """
                from datetime import datetime, timezone

                def utc_day(stamp):
                    return datetime.fromisoformat(stamp).astimezone(timezone.utc).date().isoformat()
            """,
            ),
            "window.py": (
                """
                def contains(day, start, stop):
                    return start <= day <= stop
            """,
                """
                def contains(day, start, stop):
                    return start <= day < stop
            """,
            ),
        },
        "from metrics import daily",
        (
            ("prev", "daily([('2024-03-01T01:00+08:00',7)],'2024-02-01','2024-03-03')", [("2024-02-29", 7)]),
            ("next", "daily([('2024-12-31T22:00-04:00',2)],'2024-01-01','2025-01-05')", [("2025-01-01", 2)]),
            ("empty", "daily([], '2024-01-01','2025-01-01')", []),
        ),
        "from calendar_key import utc_day\nfrom window import contains",
        (
            ("end", "contains('2024-02-02','2024-02-01','2024-02-02')", False),
            ("point", "daily([('2024-05-01T00:00Z',1)],'2024-05-01','2024-05-01')", []),
            ("midnight", "utc_day('2024-03-01T00:05+00:30')", "2024-02-29"),
            (
                "cancel",
                "daily([('2024-01-01T23:00Z',3),('2024-01-02T02:00+03:00',-3)],'2024-01-01','2024-01-02')",
                [("2024-01-01", 0)],
            ),
            ("boundary", "daily([('2024-03-31T20:30-04:00',3)],'2024-03-30','2024-04-01')", []),
        ),
    ),
    Defect(
        "orders",
        "库存预留、撤销和事件重放",
        "reserveStockOld",
        "directory",
        "订单行由商品名和正数量组成。预留前合并同名商品，任一商品不足则库存完全不变且允许重试。"
        "同一订单成功预留只能扣一次，已撤销的订单号不能复用。取消仅将该订单的数量加回当时库存一次，未知订单不影响库存。",
        {
            "orders.py": """
                from stock import take, release
                from ledger import may_book

                def process(initial, events):
                    stock = initial.copy()
                    orders = {}
                    for kind, oid, rows in events:
                        if kind == 'book' and may_book(orders, oid):
                            reserved = take(stock, rows)
                            if reserved is not None:
                                orders[oid] = reserved
                        elif kind == 'cancel' and orders.get(oid):
                            release(stock, orders[oid])
                            orders[oid] = None
                    return stock
            """,
            "stock.py": (
                """
                def take(stock, rows):
                    for item, qty in rows:
                        if stock.get(item, 0) < qty:
                            return None
                        stock[item] -= qty
                    return dict(rows)

                def release(stock, reserved):
                    stock.update(reserved)
            """,
                """
                def take(stock, rows):
                    amounts = {}
                    for item, qty in rows:
                        amounts[item] = amounts.get(item, 0) + qty
                    if any(stock.get(item, 0) < qty for item, qty in amounts.items()):
                        return None
                    for item, qty in amounts.items():
                        stock[item] -= qty
                    return amounts

                def release(stock, reserved):
                    for item, qty in reserved.items():
                        stock[item] += qty
            """,
            ),
            "ledger.py": (
                """
                def may_book(orders, oid):
                    return not orders.get(oid)
            """,
                """
                def may_book(orders, oid):
                    return oid not in orders
            """,
            ),
        },
        "from orders import process",
        (
            ("atomic", "process({'a':3},[('book',1,[('a',2),('a',2)])])", {"a": 3}),
            ("restore", "process({'a':6},[('book',1,[('a',2)]),('cancel',1,[])])", {"a": 6}),
            ("duplicate", "process({'a':6},[('book',1,[('a',2)]),('book',1,[('a',2)])])", {"a": 4}),
        ),
        "from stock import take\nfrom ledger import may_book",
        (
            ("closed", "may_book({1:None},1)", False),
            (
                "replay",
                "process({'a':5},[('book',1,[('a',3)]),('cancel',1,[]),('book',1,[('a',2)])])",
                {"a": 5},
            ),
            ("combined", "take({'a':4},[('a',1),('a',2)])", {"a": 3}),
            (
                "interleave",
                "process({'a':9},[('book',1,[('a',2),('a',1)]),('book',2,[('a',2)]),('cancel',1,[]),('cancel',1,[])])",
                {"a": 7},
            ),
            ("retry", "process({'a':4},[('book',1,[('a',1),('b',2)]),('book',1,[('a',2)])])", {"a": 2}),
        ),
    ),
    Defect(
        "build-plan",
        "模块的依赖展开和多入口合并",
        "oldDependencyPass",
        "missing",
        "每个入口按依赖声明顺序做深度优先后序遍历，未声明的模块作为叶子。"
        "共享依赖只输出一次，多入口按传入顺序保留首次出现的位置。遇到环时整个计划返回 None，不要把菱形依赖误判为环。",
        {
            "planner.py": """
                from walk import expand
                from combine import merge

                def plan(graph, roots):
                    try:
                        return merge([expand(graph, root) for root in roots])
                    except ValueError:
                        return None
            """,
            "walk.py": (
                """
                def expand(graph, root):
                    seen = set()
                    order = []

                    def visit(node):
                        if node in seen:
                            return
                        seen.add(node)
                        for child in graph.get(node, []):
                            visit(child)
                        order.append(node)

                    visit(root)
                    return order
            """,
                """
                def expand(graph, root):
                    seen, visiting = set(), set()
                    order = []

                    def visit(node):
                        if node in visiting:
                            raise ValueError(node)
                        if node in seen:
                            return
                        visiting.add(node)
                        for child in graph.get(node, []):
                            visit(child)
                        visiting.remove(node)
                        seen.add(node)
                        order.append(node)

                    visit(root)
                    return order
            """,
            ),
            "combine.py": (
                """
                def merge(groups):
                    return [name for group in groups for name in group]
            """,
                """
                def merge(groups):
                    return list(dict.fromkeys(name for group in groups for name in group))
            """,
            ),
        },
        "from planner import plan",
        (
            ("loop", "plan({'a':['b'],'b':['a']}, ['a'])", None),
            ("leaf", "plan({}, ['tool'])", ["tool"]),
            ("diamond", "plan({'a':['x','y'],'x':['z'],'y':['z']},['a'])", ["z", "x", "y", "a"]),
        ),
        "from combine import merge",
        (
            ("share", "merge([['z','y'],['z','x']])", ["z", "y", "x"]),
            ("roots", "plan({'b':['x'],'a':['x']},['b','a','b'])", ["x", "b", "a"]),
            ("second_cycle", "plan({'b':['b']},['a','b'])", None),
            ("empty", "plan({},[])", []),
            ("ordered", "plan({'a':['r','p','r']},['a','p'])", ["r", "p", "a"]),
        ),
    ),
    Defect(
        "cursor",
        "同秒事件的游标翻页",
        "fetchEventsV0",
        "read",
        "记录为 (秒, 唯一编号)。按秒降序、同秒按编号升序。游标是上一页末条，即使它已被删除也要按该双字段边界严格续查。"
        "页长为正，仅在还有记录时返回下一游标。不得修改输入。",
        {
            "events.py": """
                from ordering import newest
                from cursor import follows

                def page(records, size, after=None):
                    remaining = [r for r in newest(records) if after is None or follows(r, after)]
                    items = remaining[:size]
                    return items, items[-1] if len(remaining) > size else None
            """,
            "ordering.py": (
                """
                def newest(records):
                    return sorted(records, reverse=True)
            """,
                """
                def newest(records):
                    return sorted(records, key=lambda r: (-r[0], r[1]))
            """,
            ),
            "cursor.py": (
                """
                def follows(item, after):
                    return item[0] < after[0]
            """,
                """
                def follows(item, after):
                    return (-item[0], item[1]) > (-after[0], after[1])
            """,
            ),
        },
        "from events import page",
        (
            ("tie", "page([(8,2),(7,3),(8,1)],2)", ([(8, 1), (8, 2)], (8, 2))),
            ("empty", "page([],1)", ([], None)),
            ("later", "page([(6,3),(5,2)],1,(6,3))", ([(5, 2)], None)),
        ),
        "from cursor import follows\nfrom ordering import newest",
        (
            ("same_second", "follows((8,5),(8,2))", True),
            ("strict", "follows((7,2),(7,2))", False),
            ("removed", "page([(9,1),(9,5),(8,4)],1,(9,3))", ([(9, 5)], (9, 5))),
            ("sort", "newest([(1,1),(3,2),(3,1)])", [(3, 1), (3, 2), (1, 1)]),
            ("second", "page([(8,2),(8,1),(7,3)],2,(8,1))", ([(8, 2), (7, 3)], None)),
        ),
    ),
    Defect(
        "csv",
        "带引号的库存 CSV 导入",
        "loadLegacySheet",
        "directory",
        "解析标准逗号 CSV，支持带引号的逗号、双引号转义和字段内换行，忽略空行。表头开头可能有 BOM，"
        "列名去除两端空白再转小写。只把 qty 列转换为整数，空白数量为 None，显式 0 必须保留，其余列原样返回。",
        {
            "importer.py": """
                from rows import records
                from columns import convert

                def load(text):
                    rows = records(text)
                    if not rows:
                        return []
                    return [convert(rows[0], row) for row in rows[1:]]
            """,
            "rows.py": (
                """
                def records(text):
                    return [line.split(',') for line in text.splitlines() if line]
            """,
                """
                import csv
                from io import StringIO

                def records(text):
                    return [row for row in csv.reader(StringIO(text.lstrip('\ufeff'), newline='')) if row]
            """,
            ),
            "columns.py": (
                """
                def convert(header, values):
                    row = dict(zip(header, values))
                    if 'qty' in row:
                        row['qty'] = int(row['qty'] or 0)
                    return row
            """,
                """
                def convert(header, values):
                    row = {k.lstrip('\ufeff').strip().lower(): v for k, v in zip(header, values)}
                    if 'qty' in row:
                        raw = row['qty'].strip()
                        row['qty'] = int(raw) if raw else None
                    return row
            """,
            ),
        },
        "from importer import load",
        (
            ("comma", r"""load('qty,name\n2,"red,blue"')""", [{"name": "red,blue", "qty": 2}]),
            ("plain", r"""load('name,qty\na,0')""", [{"name": "a", "qty": 0}]),
            ("blank", r"""load('\n\n')""", []),
        ),
        "from columns import convert\nfrom rows import records",
        (
            (
                "empty_qty",
                r"""convert(['\ufeff Item ',' QTY '],['  a ',' '])""",
                {"item": "  a ", "qty": None},
            ),
            (
                "zero",
                r"""load('\ufeffNAME, Qty \nzero,0\nnone,')""",
                [{"name": "zero", "qty": 0}, {"name": "none", "qty": None}],
            ),
            ("multiline", r"""load('name,tag\n"a\nb",x\n\n')""", [{"name": "a\nb", "tag": "x"}]),
            ("escaped", r"""records('name\n"a""b"')""", [["name"], ['a"b']]),
            ("other", r"""load(' ITEM ,label\n001,  text ')""", [{"item": "001", "label": "  text "}]),
        ),
    ),
    Defect(
        "routes",
        "路径分段和静态路由优先级",
        "matchEndpointV1",
        "missing",
        "路由是以斜线分隔的模板，冒号开头是整段变量。请求路径忽略首尾斜线，先按斜线分段，再各自进行一次百分号解码。"
        "加号保留原义。所有命中的模板中，固定段越多越优先，同分保留注册顺序。返回模板和参数，未命中返回 None。",
        {
            "dispatch.py": """
                from segments import split_path
                from registry import choose

                def resolve(patterns, path):
                    actual = split_path(path)
                    hits = []
                    for pattern in patterns:
                        parts = pattern.strip('/').split('/')
                        if len(parts) != len(actual):
                            continue
                        params = {}
                        for part, value in zip(parts, actual):
                            if part.startswith(':'):
                                params[part[1:]] = value
                            elif part != value:
                                break
                        else:
                            hits.append((pattern, params))
                    return choose(hits)
            """,
            "segments.py": (
                """
                from urllib.parse import unquote_plus

                def split_path(path):
                    return unquote_plus(path.strip('/')).split('/')
            """,
                """
                from urllib.parse import unquote

                def split_path(path):
                    return [unquote(part) for part in path.strip('/').split('/')]
            """,
            ),
            "registry.py": (
                """
                def choose(hits):
                    return hits[0] if hits else None
            """,
                """
                def choose(hits):
                    def specificity(hit):
                        return sum(not part.startswith(':') for part in hit[0].strip('/').split('/'))
                    return max(hits, key=specificity, default=None)
            """,
            ),
        },
        "from dispatch import resolve",
        (
            ("slash", "resolve(['/item/:id'], '/item/a%2Fb/')", ("/item/:id", {"id": "a/b"})),
            ("none", "resolve(['/item/:id'], '/other/7')", None),
            ("literal", "resolve(['/p/:name'],'p/a+b')", ("/p/:name", {"name": "a+b"})),
        ),
        "from segments import split_path\nfrom registry import choose",
        (
            ("prefer", "resolve(['/u/:id','/u/me'],'/u/me')", ("/u/me", {})),
            ("ties", "resolve(['/:kind/item','/p/:id'],'/p/item')", ("/:kind/item", {"kind": "p"})),
            ("single_decode", "split_path('/p/a%252Fb/a+b/')", ["p", "a%2Fb", "a+b"]),
            ("mixed", "resolve(['/:g/:i','/p/:i'],'/p/x%2Fy')", ("/p/:i", {"i": "x/y"})),
            ("choose", "choose([('/:p',{'p':'list'}),('/list',{})])", ("/list", {})),
        ),
    ),
    Defect(
        "slots",
        "日程合并和空闲槽位",
        "collectLegacySlots",
        "read",
        "时间为整数分钟，区间左闭右开。先裁剪到营业窗口，丢掉空区间，合并相交或相接的占用段。"
        "从营业起点对齐固定步长，在窗口中列出与占用不交叠的完整预约开始时间，预约长度可以和步长不同，刚好贴边也允许。",
        {
            "schedule.py": """
                from blocks import merge
                from grid import starts

                def slots(busy, opening, closing, duration=10, step=10):
                    blocks = merge(busy, opening, closing)
                    result = []
                    low = opening
                    for start, end in blocks:
                        result.extend(starts(low, start, opening, duration, step))
                        low = end
                    result.extend(starts(low, closing, opening, duration, step))
                    return result
            """,
            "blocks.py": (
                """
                def merge(busy, opening, closing):
                    result = []
                    for a, b in sorted(busy):
                        a, b = max(opening, a), min(closing, b)
                        if a >= b:
                            continue
                        if result and result[-1][1] > a:
                            result[-1] = (result[-1][0], b)
                        else:
                            result.append((a, b))
                    return result
            """,
                """
                def merge(busy, opening, closing):
                    result = []
                    for a, b in sorted(busy):
                        a, b = max(opening, a), min(closing, b)
                        if a >= b:
                            continue
                        if result and result[-1][1] >= a:
                            result[-1] = (result[-1][0], max(result[-1][1], b))
                        else:
                            result.append((a, b))
                    return result
            """,
            ),
            "grid.py": (
                """
                def starts(low, high, origin, duration, step):
                    return list(range(low, high - duration + 1, step))
            """,
                """
                def starts(low, high, origin, duration, step):
                    aligned = low + (origin - low) % step
                    return list(range(aligned, high - duration + 1, step))
            """,
            ),
        },
        "from schedule import slots",
        (
            ("nested", "slots([(10,50),(20,30)],0,60)", [0, 50]),
            ("touch", "slots([(10,20),(20,30)],0,40)", [0, 30]),
            ("empty", "slots([],10,30)", [10, 20]),
        ),
        "from blocks import merge\nfrom grid import starts",
        (
            ("origin", "starts(22,50,5,10,10)", [25, 35]),
            ("adjacent", "merge([(10,20),(18,19),(20,30)],0,40)", [(10, 30)]),
            ("clip", "slots([(-7,13),(50,70),(55,55)],5,55,5,10)", [15, 25, 35, 45]),
            ("boundary", "slots([(18,26)],3,48,15,10)", [3, 33]),
            ("small", "slots([(0,28)],0,40,12,10)", []),
        ),
    ),
    Defect(
        "ttl-lru",
        "有过期时间的 LRU 缓存",
        "readExpiredV1",
        "directory",
        "事件按秒递增，同秒按输入顺序。put 的参数为值和存活秒数；过期时刻本身已经无效。"
        "每个事件开始时先清理过期项。命中读取和覆盖写都将键移到最近端，超限淘汰最久未访问的键。"
        "非正的存活时间删除该键，容量为零不存。输出每次 get 的结果，缺失为 None，不丢失零值。",
        {
            "simulation.py": """
                from lifetime import expire
                from eviction import read, write

                def replay(capacity, events):
                    items = {}
                    answers = []
                    for now, kind, key, *args in events:
                        expire(items, now)
                        if kind == 'get':
                            answers.append(read(items, key))
                        else:
                            value, ttl = args
                            if ttl <= 0:
                                items.pop(key, None)
                            else:
                                write(items, capacity, key, value, now + ttl)
                    return answers
            """,
            "lifetime.py": (
                """
                def expire(items, now):
                    for key, (_, deadline) in list(items.items()):
                        if deadline < now:
                            del items[key]
            """,
                """
                def expire(items, now):
                    for key, (_, deadline) in list(items.items()):
                        if deadline <= now:
                            del items[key]
            """,
            ),
            "eviction.py": (
                """
                def read(items, key):
                    if key not in items:
                        return None
                    return items[key][0]

                def write(items, capacity, key, value, deadline):
                    items[key] = (value, deadline)
                    if len(items) > capacity:
                        del items[next(iter(items))]
            """,
                """
                def read(items, key):
                    if key not in items:
                        return None
                    items[key] = items.pop(key)
                    return items[key][0]

                def write(items, capacity, key, value, deadline):
                    items.pop(key, None)
                    items[key] = (value, deadline)
                    if len(items) > capacity:
                        del items[next(iter(items))]
            """,
            ),
        },
        "from simulation import replay",
        (
            ("expires", "replay(2,[(1,'put','a',3,2),(2,'get','a'),(3,'get','a')])", [3, None]),
            ("miss", "replay(2,[(0,'get','a')])", [None]),
            ("zero", "replay(1,[(2,'put','a',0,2),(2,'get','a')])", [0]),
        ),
        "from lifetime import expire",
        (
            (
                "touch",
                "replay(2,[(0,'put','a',1,8),(1,'put','b',2,8),(2,'get','a'),(3,'put','c',3,8),(4,'get','b')])",
                [1, None],
            ),
            (
                "refresh",
                "replay(2,[(0,'put','a',1,8),(1,'put','b',2,8),(2,'put','a',4,8),(3,'put','c',3,8),(4,'get','a')])",
                [4],
            ),
            (
                "before_evict",
                "replay(2,[(0,'put','a',1,9),(1,'put','b',2,1),(2,'put','c',3,8),(3,'get','a')])",
                [1],
            ),
            ("zero_capacity", "replay(0,[(0,'put','x',1,2),(1,'get','x')])", [None]),
            ("delete", "replay(1,[(0,'put','k',2,7),(1,'put','k',5,0),(1,'get','k')])", [None]),
        ),
    ),
    Defect(
        "leaderboard",
        "多轮成绩归并和并列排名",
        "sortLegacyBoard",
        "missing",
        "参赛者名称先去掉两端空白并用 casefold 规范化，忽略空名称。同一人保留最高成绩，允许负分。"
        "按分数降序、同分按规范名升序。使用竞赛排名（1、1、3），按名次上限截取且保留边界全部并列，非正上限为空。",
        {
            "board.py": """
                from results import best
                from standings import ranked

                def board(attempts, limit):
                    return ranked(best(attempts), limit)
            """,
            "results.py": (
                """
                def best(attempts):
                    scores = {}
                    for name, score in attempts:
                        key = name.lower()
                        scores[key] = max(score, scores.get(key, 0))
                    return scores
            """,
                """
                def best(attempts):
                    scores = {}
                    for name, score in attempts:
                        key = name.strip().casefold()
                        if key:
                            scores[key] = max(score, scores.get(key, score))
                    return scores
            """,
            ),
            "standings.py": (
                """
                def ranked(scores, limit):
                    rows = sorted(scores.items(), key=lambda p: (-p[1], p[0]))
                    return [(i, name, score) for i, (name, score) in enumerate(rows[:limit], 1)]
            """,
                """
                def ranked(scores, limit):
                    rows = sorted(scores.items(), key=lambda p: (-p[1], p[0]))
                    result = []
                    for i, (name, score) in enumerate(rows, 1):
                        if i == 1 or score != rows[i - 2][1]:
                            rank = i
                        if rank > limit:
                            break
                        result.append((rank, name, score))
                    return result
            """,
            ),
        },
        "from board import board",
        (
            ("normalize", "board([(' Ada ',4),('ADA',6),(' ',9)],4)", [(1, "ada", 6)]),
            ("negative", "board([('Bee',-1),('C',-2)],3)", [(1, "bee", -1), (2, "c", -2)]),
            ("limit", "board([('x',1),('y',2)],1)", [(1, "y", 2)]),
        ),
        "from standings import ranked\nfrom results import best",
        (
            ("ties", "ranked({'b':8,'a':8,'c':7},3)", [(1, "a", 8), (1, "b", 8), (3, "c", 7)]),
            ("cut", "board([('Z',3),('a',3),('k',1)],1)", [(1, "a", 3), (1, "z", 3)]),
            ("casefold", "best([('Straße',-3),('STRASSE',-7)])", {"strasse": -3}),
            ("nonpositive", "ranked({'a':4,'b':1},-1)", []),
            (
                "mid_tie",
                "board([('a',5),('b',4),('C',4),('d',1)],2)",
                [(1, "a", 5), (2, "b", 4), (2, "c", 4)],
            ),
        ),
    ),
)
