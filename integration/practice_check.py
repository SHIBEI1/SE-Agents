"""Independent arithmetic checks for the browser delivery."""
import operator
import re


def exercise(root):
    from playwright.sync_api import sync_playwright

    ops = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
    checks = []
    with sync_playwright() as driver:
        for channel in (None, "msedge", "chrome"):
            try:
                browser = driver.chromium.launch(headless=True, channel=channel)
                break
            except Exception:
                continue
        else:
            raise RuntimeError("浏览器不可用，未验证")
        try:
            page = browser.new_page(service_workers="block")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("requestfailed", lambda r: errors.append(r.url))
            page.set_default_timeout(5000)
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(root.as_uri() + "/")
                       else r.abort())
            page.goto((root / "index.html").as_uri())
            initial = page.inner_text("#score")
            check_invalid_inputs(page, initial)
            for i, op in enumerate(list(ops) * 2):
                question = page.inner_text("#question").strip()
                match = re.fullmatch(r"(-?\d+)\s*([+*/-])\s*(-?\d+)", question)
                if not match or match[2] != op:
                    raise ValueError(f"出题顺序不符 {question}")
                expected = ops[op](int(match[1]), int(match[3]))
                if expected != int(expected):
                    raise ValueError("除法须整除")
                value = int(expected) + (i == 1)
                page.fill("#answer", str(value))
                page.press("#answer", "Enter")
                feedback = page.inner_text("#result")
                score = page.inner_text("#score")
                if not re.search(rf"(?<!\d){max(1, i)}\s*/\s*{i+1}(?!\d)", score):
                    raise ValueError(f"计分错误 {score}")
                if (i == 1 and ("错误" not in feedback or not re.search(
                        rf"(?<![-\d]){int(expected)}(?!\d)", feedback))) or (i != 1 and "正确" not in feedback):
                    raise ValueError(f"反馈错误 {feedback}")
                checks.append(dict(question=question, answer=value, feedback=feedback, score=score))
                if page.is_editable("#answer"):
                    raise ValueError("提交后未锁定输入")
                if i < 7:
                    page.click("#next")
            if page.is_visible("#next") and page.is_enabled("#next"):
                raise ValueError("满轮仍能继续出题")
            page.get_by_role("button", name="重新开始").click()
            if page.inner_text("#score") != initial or not page.is_editable("#answer"):
                raise ValueError("重新开始未重置分数或解锁")
            if errors:
                raise ValueError(str(errors))
        finally:
            browser.close()
    return checks


def check_invalid_inputs(page, initial):
    if not re.search(r"0\s*/\s*0", initial):
        raise ValueError("初始分数不为 0/0")
    for invalid in ("", "1.5", "abc"):
        if invalid == "abc" and page.get_attribute("#answer", "type") == "number":
            page.fill("#answer", "")
            page.locator("#answer").press_sequentially(invalid)
        else:
            page.fill("#answer", invalid)
        page.press("#answer", "Enter")
        if not page.inner_text("#result").strip():
            raise ValueError("非法输入未提供反馈")
        if page.inner_text("#score") != initial or not page.is_editable("#answer"):
            raise ValueError("非法输入改变计分或锁题")
