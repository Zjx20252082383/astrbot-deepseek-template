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
CHANGES = {"type": "array", "minItems": 1, "items": {
    "type": "object", "additionalProperties": False, "required": ["category"],
    "properties": {
        "category": {"type": "string", "description": "原类别代码，每类一次"},
        "replace": {"type": "integer", "description": "换掉的笔数，非保留笔数"},
        "with_category": {"type": "string", "description": "替代类别代码，默认按账单均价"},
        "replacement_price": {**MONEY, "description": "替代单价，覆盖替代类别均价"},
        "exclude": {**MONEY, "description": "用户说明下期不再发生的本类金额，从预测基准剔除，不算主动节省，单独使用"},
        "halve": {"type": "boolean", "description": "原笔数减半，按原均价计算，单独使用。奇数需另选明确笔数"},
        "remove": {"type": "integer", "description": "额外取消且完全无替代开销的笔数"},
        "unit_price": {**MONEY, "description": "本类原有笔数中保留部分的新均价"},
        "budget": {**MONEY, "description": "该类最终总额，含从别类换入的费用，与逐笔调整互斥"},
        "source": {"type": "string", "enum": ["user", "assumption"],
                   "description": "价格、预算或调整依据来自用户或假设，仅标注来源，不改变算式"},
    },
}}
TOOLS = [
    function("calculate", "按账单变量计算，可一次传多个算式。支持数字、括号和加减乘除。", {
        "expressions": {"type": "array", "items": {"type": "string"}},
    }, ["expressions"]),
    function("simulate_spending", "一次核算完整组合及可选的其他设想，均从本期账单独立计算。返回各类增减、净省、目标缺口。金额为元。", {
        "goal": {**MONEY, "description": "期望少花金额"},
        "max_replace": {"type": "integer", "minimum": 0, "description": "用户明确允许的最多替换笔数，各方案共用此上限"},
        "changes": CHANGES,
        "alternatives": {"type": "array", "maxItems": 5, "items": CHANGES,
                         "description": "可选，每个元素是另一整套调整，独立于首套"},
    }, ["changes"]),
]


def money(value):
    if type(value) not in (int, float) or not 0 <= value <= 90071992547409:
        raise ValueError("金额需为非负数")
    amount = Fraction(str(value))
    if (amount * 100).denominator != 1:
        raise ValueError("金额最多两位小数")
    return amount


CHANGE_KEYS = set(CHANGES["items"]["properties"])
FOOD_ITEMS = {"canteen", "tea", "delivery", "dinner"}


def simulate(args, values, render):
    changes = args["changes"]
    if not isinstance(changes, list) or not changes:
        raise ValueError("需要调整项目")
    limit = args.get("max_replace")
    if "max_replace" in args and (type(limit) is not int or limit < 0):
        raise ValueError("替换上限需为非负整数")
    replacements = 0
    flexible_swap = None
    used = set()
    destinations = set()
    incoming = {}
    balances = {}
    extra_cost = 0
    excluded = {}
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
        count = int(values[code + "_count"])
        line = {"category": code, "original": render(values[code])}
        if "source" in item and item["source"] not in ("user", "assumption"):
            raise ValueError("请区分用户提供的金额与假设")
        if {"budget", "unit_price", "replacement_price"}.intersection(item):
            line["source"] = item.get("source", "assumption")
            line["inputs"] = {key: render(money(item[key])) for key in ("budget", "unit_price", "replacement_price")
                              if key in item}
        if "halve" in item:
            if item["halve"] is not True or set(item) - {"category", "halve", "source"} or count % 2:
                raise ValueError("减半需为偶数笔且单独使用，否则请明确减少几笔")
            item = {"category": code, "remove": count // 2}
        if "exclude" in item:
            amount = money(item["exclude"])
            if set(item) - {"category", "exclude", "source"} or not 0 < amount <= values[code]:
                raise ValueError("仅剔除本类不再发生的金额，不能重复调整或超过原额")
            excluded[code] = amount
            balances[code] = values[code] - amount
            changed_budgets.add(code)
            continue
        if "budget" in item:
            if set(item) - {"category", "budget", "source"}:
                raise ValueError("类别总预算与逐笔调整不能重复")
            after = money(item["budget"])
            balances[code] = after
            changed_budgets.add(code)
        else:
            if set(item) - CHANGE_KEYS:
                raise ValueError("未知调整参数")
            replace = item.get("replace", 0)
            remove = item.get("remove", 0)
            if any(type(n) is not int or n < 0 for n in (replace, remove)) or replace + remove > count:
                raise ValueError("调整次数超出账单笔数")
            replacements += replace
            if limit is not None and replacements > limit:
                raise ValueError(f"超过用户允许的{limit}次替换上限")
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
                if destination is not None:
                    if destination + "_mean" not in values or destination == code:
                        raise ValueError("请核对替代类别，新类别可只传替代单价")
                    destinations.add(destination)
                    incoming[destination] = incoming.get(destination, 0) + cost
                    before = int(values[destination + "_count"])
                    counts[destination] = counts.get(destination, before) + replace
                    line["destination"] = destination
                else:
                    extra_cost += cost
                line["original_replaced_cost"] = render(replace * values[code + "_mean"])
                difference = values[code + "_mean"] - price
                net = render(replace * difference)
                equation = f"{replace} × {render(difference)} = {net}"
                if Fraction(render(difference)) != difference:
                    equation = f"{net}（按未舍入均价计算）"
                line["swap"] = {
                    "count": replace,
                    "from_price": render(values[code + "_mean"]),
                    "to_price": render(price),
                    "net": equation,
                }
                if difference > 0 and "goal" in args and not remove and "unit_price" not in item:
                    flexible_swap = (replace, difference, count, destination)
                if difference > 0 and "goal" in args and len(changes) == 1 and not remove and "unit_price" not in item:
                    minimum = math.ceil(money(args["goal"]) / difference)
                    available = min(count, limit) if limit is not None else count
                    if minimum <= available:
                        line["minimum_for_goal"] = {"replace": minimum, "saved": render(minimum * difference)}
                    else:
                        line["maximum_possible_saving"] = render(available * difference)
            elif "with_category" in item or "replacement_price" in item:
                raise ValueError("请指定换掉的笔数")
            unit = money(item["unit_price"]) if "unit_price" in item else values[code + "_mean"]
            balances[code] = remaining * unit
            after = balances[code] + cost
            line.update(remaining=remaining, replacement_cost=render(cost), replaced=replace,
                        removed=remove, remaining_cost=render(remaining * unit))
            line["count_check"] = f"原{count}笔 − 换掉{replace}笔 − 额外取消{remove}笔 = 剩{remaining}笔"
        delta = values[code] - after
        line.update(saved=render(delta), including_replacement=render(after))
        breakdown.append(line)
    touched = used | destinations
    if "food" in touched and touched.intersection(FOOD_ITEMS):
        raise ValueError("餐饮已经包含各餐饮子项，请分项试算")
    # A final category budget already includes purchases transferred into it.
    # Apply transfers after all changes so the order of changes doesn't matter.
    for code, cost in incoming.items():
        if code in excluded:
            raise ValueError("剔除项不能同时作为换入类别")
        if code in changed_budgets:
            if balances[code] < cost:
                raise ValueError("最终预算不足以支付换入费用")
            line = next(row for row in breakdown if row["category"] == code)
            line["saved"] = render(values[code] + cost - balances[code])
        else:
            balances[code] = balances.get(code, values[code]) + cost
    saved = sum(values[code] - amount for code, amount in balances.items()) - extra_cost
    baseline = values["total"] - sum(excluded.values())
    saved -= sum(excluded.values())
    # Expand food into disjoint components, including untouched categories.
    projected = {key[:-5]: values[key[:-5]] for key in values if key.endswith("_mean")}
    projected.update(balances)
    if "food" in touched:
        for code in FOOD_ITEMS:
            projected.pop(code, None)
    elif "food" in projected:
        rest = projected.pop("food") - sum(values.get(k, 0) for k in FOOD_ITEMS)
        if rest:
            projected["other_food"] = rest
    if extra_cost:
        projected["replacement"] = extra_cost
    if sum(projected.values()) != baseline - saved or any(v < 0 for v in projected.values()):
        raise ValueError("请核对分类与合计，避免重复计入")
    result = {"baseline": render(baseline), "projected": {k: render(v) for k, v in projected.items()},
              "excluded": {k: render(v) for k, v in excluded.items()},
              "items": breakdown, "saved": render(saved), "new_total": render(baseline - saved),
              "balances": {code: {"before": render(values[code]), "after": render(amount),
                                  "change": render(amount - values[code])}
                           for code, amount in balances.items()}}
    result["counts_after"] = {
        code: {"before": int(values[code + "_count"]), "after": count}
        for code, count in counts.items() if code not in changed_budgets
    }
    if not changed_budgets:
        result["new_total_count"] = new_count
    if "goal" in args:
        goal = money(args["goal"])
        if flexible_swap and len(changes) > 1:
            replace, difference, count, destination = flexible_swap
            if replacements == replace and destination not in changed_budgets:
                other = saved - replace * difference
                minimum = max(0, math.ceil((goal - other) / difference))
                available = min(count, limit) if limit is not None else count
                if minimum <= available:
                    result["combined_minimum"] = {"replace": minimum, "saved": render(other + minimum * difference)}
        result.update(goal=render(goal), gap=render(max(0, goal - saved)), target_budget=render(baseline - goal),
                      reached=saved >= goal, surplus=render(max(0, saved - goal)))
    return result


def describe_trial(trial, labels):
    """Separate category cash flows from the net effect of each substitution."""
    if "error" in trial:
        return trial
    rows = []
    for code, amounts in trial["balances"].items():
        if code in trial["excluded"]:
            continue
        counts = trial["counts_after"].get(code)
        count = f"{counts['before']}→{counts['after']}笔，" if counts else ""
        change = amounts["change"]
        direction = "减少" if change.startswith("-") else "增加"
        delta = "金额不变" if change == "0.00" else direction + change.lstrip("-")
        rows.append(f"{labels[code]}：{count}{amounts['before']}→{amounts['after']}元，{delta}")
    summary = {"各类支出变化（元）": rows, "合计净省": trial["saved"], "预计新总额": trial["new_total"]}
    names = {**labels, "other_food": "其他餐饮", "replacement": "其他替代费用"}
    summary["预测基准"] = trial["baseline"]
    summary["预计各项（含未调整项，按未舍入金额合计）"] = {
        names[k]: v for k, v in trial["projected"].items()}
    if trial["excluded"]:
        summary["下期不再发生（不算节省）"] = {names[k]: v for k, v in trial["excluded"].items()}
    if "combined_minimum" in trial:
        minimum = trial["combined_minimum"]
        summary["其他调整不变时最少替换"] = f"{minimum['replace']}次，共省{minimum['saved']}"
    if "target_budget" in trial:
        summary["目标支出"] = trial["target_budget"]
    if "new_total_count" in trial:
        summary["预计总笔数"] = trial["new_total_count"]
    if "gap" in trial:
        summary.update(目标=trial["goal"], 达标=trial["reached"], 还差=trial["gap"], 超出目标的节省=trial["surplus"])
    for item in trial["items"]:
        label = labels[item["category"]]
        if item.get("removed"):
            before = trial["counts_after"][item["category"]]["before"]
            summary[label + "取消笔数"] = (f"{item['count_check']}，取消占原笔数"
                                      f"{100 * item['removed'] / before:.2f}%")
        if "source" in item:
            source = "用户提供" if item["source"] == "user" else "假设"
            names = {"budget": "最终预算", "unit_price": "保留部分均价", "replacement_price": "替代单价"}
            summary[label + source] = {names[k]: v for k, v in item["inputs"].items()}
        if "swap" in item:
            destination = labels.get(item.get("destination"), "替代品")
            summary[f"{label}换{destination}（已计入合计）"] = (
                f"换{item['replaced']}笔，原费用{item['original_replaced_cost']}，"
                f"替代费用{item['replacement_cost']}，换购净省{item['swap']['net']}")
        if "minimum_for_goal" in item:
            minimum = item["minimum_for_goal"]
            summary["另算仅靠替换达标的最少次数"] = f"{minimum['replace']}次，净省{minimum['saved']}"
        if "maximum_possible_saving" in item:
            summary["仅靠替换最多净省"] = item["maximum_possible_saving"]
    return summary


def tool_feedback(result, labels):
    if "scenarios" in result:
        return {f"独立试算{i}": describe_trial(trial, labels)
                for i, trial in enumerate(result["scenarios"], 1)}
    if "balances" in result and "items" in result:
        return describe_trial(result, labels)
    return result


def execute(call, values, calculate, render):
    try:
        args = json.loads(call["arguments"])
        if not isinstance(args, dict):
            raise ValueError("请核对计算参数")
        if call["name"] == "simulate_spending":
            alternatives = args.get("alternatives", [])
            if not isinstance(alternatives, list) or len(alternatives) > 5:
                raise ValueError("请传入最多五套额外调整")
            trials = []
            for index, changes in enumerate([args["changes"], *alternatives]):
                if index and isinstance(changes, dict):
                    # A flat list could describe one combination or several.
                    # Don't infer group boundaries or silently change the user's plan.
                    trials.append({"error": "备选未核算。alternatives 需按方案分组，如 [[调整A, 调整B], [调整C]]，每组独立从原账单算起。"})
                    continue
                try:
                    trials.append(simulate({**args, "changes": changes}, values, render))
                except (KeyError, TypeError):
                    trials.append({"error": "请核对调整项目"})
                except ValueError as error:
                    trials.append({"error": str(error)})
            return {"scenarios": trials} if alternatives else trials[0]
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
