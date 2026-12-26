"""Read-only tools operating solely on the authorized aggregates of one turn."""
import json
import math
from fractions import Fraction


def function(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False},
    }}


MONEY = {"type": "number", "minimum": 0}
TOOLS = [
    function("calculate", "按账单变量计算，可一次传多个算式。支持数字、括号和加减乘除。", {
        "expressions": {"type": "array", "items": {"type": "string"}},
    }, ["expressions"]),
    function("simulate_spending", "试算一套组合调整，自动扣除替代成本，算出剩余笔数、净省、总额和缺口。金额为元。", {
        "goal": {**MONEY, "description": "期望少花金额"},
        "changes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["category"],
            "properties": {
                "category": {"type": "string", "description": "原类别代码，每类一次"},
                "replace": {"type": "integer", "description": "换掉的笔数，非保留笔数"},
                "with_category": {"type": "string", "description": "替代类别代码，按其账单均价"},
                "replacement_price": {**MONEY, "description": "替代单价，已知时可代替替代类别"},
                "remove": {"type": "integer", "description": "额外取消且完全无替代开销的笔数，换餐不计入此项"},
                "unit_price": {**MONEY, "description": "剩余每笔的新均价"},
                "budget": {**MONEY, "description": "该类新总额，单独使用"},
            },
        }},
    }, ["changes"]),
]


def money(value):
    if type(value) not in (int, float) or not 0 <= value <= 90071992547409:
        raise ValueError("金额需为非负数")
    amount = Fraction(str(value))
    if (amount * 100).denominator != 1:
        raise ValueError("金额最多两位小数")
    return amount


CHANGE_KEYS = {"category", "replace", "with_category", "replacement_price", "remove", "unit_price"}


def simulate(args, values, render):
    changes = args["changes"]
    if not isinstance(changes, list) or not changes:
        raise ValueError("需要调整项目")
    saved = Fraction(0)
    used = set()
    breakdown = []
    new_count = int(values["count"])
    counts = {}
    changed_budgets = set()
    for item in changes:
        code = item["category"]
        if code == "total" or code + "_mean" not in values:
            raise ValueError("没有该类别的账单数据")
        if code in used:
            raise ValueError("请合并同类调整，避免重复计算")
        used.add(code)
        if "food" in used and used.intersection({"canteen", "tea", "delivery", "dinner"}):
            raise ValueError("餐饮已经包含各餐饮子项，请分项试算")
        count = int(values[code + "_count"])
        line = {"category": code, "original": render(values[code])}
        if "budget" in item:
            if set(item) != {"category", "budget"}:
                raise ValueError("类别总预算与逐笔调整不能重复")
            after = money(item["budget"])
            changed_budgets.add(code)
        else:
            if set(item) - CHANGE_KEYS:
                raise ValueError("未知调整参数")
            replace = item.get("replace", 0)
            remove = item.get("remove", 0)
            if any(type(n) is not int or n < 0 for n in (replace, remove)) or replace + remove > count:
                raise ValueError("调整次数超出账单笔数")
            remaining = count - replace - remove
            new_count -= remove
            counts[code] = counts.get(code, count) - replace - remove
            cost = 0
            if replace:
                if "replacement_price" in item:
                    price = money(item["replacement_price"])
                else:
                    price = values.get(item.get("with_category", "") + "_mean")
                    if price is None:
                        raise ValueError("替代价格未知，请询问用户")
                cost = price * replace
                destination = item.get("with_category")
                if destination and destination + "_mean" in values:
                    before = int(values[destination + "_count"])
                    counts[destination] = counts.get(destination, before) + replace
                    line["destination"] = destination
                line["original_replaced_cost"] = render(replace * values[code + "_mean"])
                difference = values[code + "_mean"] - price
                line["swap"] = {
                    "count": replace,
                    "from_price": render(values[code + "_mean"]),
                    "to_price": render(price),
                    "net": f"{replace} × {render(difference)} = {render(replace * difference)}",
                }
                if difference > 0 and "goal" in args and len(changes) == 1 and not remove and "unit_price" not in item:
                    minimum = math.ceil(money(args["goal"]) / difference)
                    if minimum <= count:
                        line["minimum_for_goal"] = {"replace": minimum, "saved": render(minimum * difference)}
                    else:
                        line["maximum_possible_saving"] = render(count * difference)
            elif "with_category" in item or "replacement_price" in item:
                raise ValueError("请指定换掉的笔数")
            unit = money(item["unit_price"]) if "unit_price" in item else values[code + "_mean"]
            after = remaining * unit + cost
            line.update(remaining=remaining, replacement_cost=render(cost), replaced=replace,
                        removed=remove, remaining_cost=render(remaining * unit))
            line["count_check"] = f"原{count}笔 − 换掉{replace}笔 − 额外取消{remove}笔 = 剩{remaining}笔"
        delta = values[code] - after
        saved += delta
        line.update(saved=render(delta), including_replacement=render(after))
        breakdown.append(line)
    result = {"items": breakdown, "saved": render(saved), "new_total": render(values["total"] - saved)}
    result["counts_after"] = {
        code: {"before": int(values[code + "_count"]), "after": count}
        for code, count in counts.items() if code not in changed_budgets
    }
    if not changed_budgets:
        result["new_total_count"] = new_count
    if "goal" in args:
        goal = money(args["goal"])
        result.update(gap=render(max(0, goal - saved)), target_budget=render(values["total"] - goal))
    return result


def execute(call, values, calculate, render):
    try:
        args = json.loads(call["arguments"])
        if call["name"] == "simulate_spending":
            return simulate(args, values, render)
        if call["name"] == "calculate":
            expressions = args["expressions"]
            if isinstance(expressions, list) and 0 < len(expressions) <= 32:
                result = {}
                for expr in expressions:
                    if not isinstance(expr, str) or "{" in expr or "}" in expr:
                        raise ValueError("算式格式有误")
                    value = calculate("{{" + expr + "}}", values)
                    result[expr] = value if "{" not in value else "未知变量或无效算式"
                return result
    except (KeyError, TypeError, RecursionError, json.JSONDecodeError):
        return {"error": "请核对计算参数"}
    except ValueError as error:
        return {"error": str(error)}
    return {"error": "请检查工具名称和参数"}
