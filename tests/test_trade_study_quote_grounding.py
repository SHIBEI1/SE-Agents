"""重评依据（basis_quote）校验的回归测试。

真实模型在 score_feedback 阶段常对原文做轻微改写或加标点；逐字子串匹配会
稳定误判为无效输出。本测试锁定：规范化/局部高相似改写可放行、编造原文仍被拒绝、
改变评分仍需有效依据。
"""

from assignment1 import trade_study

APPROACH = "该方案主打“最便宜的证伪”，但它产出的静态估算原型精度低，仅能展示概率与时段。"
OBJECTION = "人工更新频率有限，目录覆盖可能滞后。"


def test_exact_substring_grounded():
    assert trade_study._quote_grounded("静态估算原型精度低", [APPROACH]) is True


def test_punctuation_and_space_normalized_grounded():
    # 模型摘录时常在词间加逗号/空格或去除引号，规范化后应能匹配原文。
    assert trade_study._quote_grounded("该方案主打最便宜的证伪但它产出的静态估算原型精度低", [APPROACH]) is True
    assert trade_study._quote_grounded("该方案主打最便宜的证伪，但 它产出的静态估算原型 精度低", [APPROACH]) is True


def test_paraphrase_high_similarity_grounded():
    # 轻度同义改写（保留大部分原文字面）应放行，覆盖真实模型的改写输出。
    paraphrase = "该方案强调最便宜的证伪，但静态估算原型精度低，只能展示概率与时段"
    assert trade_study._quote_grounded(paraphrase, [APPROACH]) is True


def test_recombined_terms_grounded():
    # 真实模型常把原文术语重组成新句子（术语全部来自原文、仅语序变化），应放行。
    recombined = "静态估算原型仅能展示概率与时段，精度低，主打最便宜的证伪"
    assert trade_study._quote_grounded(recombined, [APPROACH]) is True


def test_fabricated_quote_not_grounded():
    assert trade_study._quote_grounded("该系统接入了国家级实时座位数据库", [APPROACH]) is False
    assert trade_study._quote_grounded("", [APPROACH]) is False


def test_half_true_half_fabricated_not_grounded():
    # 前半句抄原文、后半句编造，整体相似度不足，仍应判为无依据。
    assert trade_study._quote_grounded(
        "该方案产出的静态估算原型精度低，并已接入国家级实时数据库", [APPROACH],
    ) is False


def test_short_quote_requires_four_chars():
    assert trade_study._quote_grounded("空位", [APPROACH]) is False


def test_quote_from_objection_reason_grounded():
    texts = [APPROACH, OBJECTION]
    assert trade_study._quote_grounded("人工更新频率有限，目录覆盖可能滞后", texts) is True

def test_critical_tokens_cannot_be_dropped_or_replaced():
    for original, quote in [
        ("首版不支持在线预约自习座位", "首版支持在线预约自习座位"),
        ("首版不支持在线预约自习座位", "支持在线预约自习座位"),
        ("首版禁止使用外部实时接口", "首版允许使用外部实时接口"),
        ("数据必须在10秒内返回", "数据必须在1秒内返回"),
        ("响应时间不超过300毫秒", "响应时间不超过300秒"),
        ("响应时间不超过300毫秒", "响应时间不少于300毫秒"),
        ("响应时间≤1.5秒", "响应时间≥1.5秒"),
        ("响应时间<1.5秒", "响应时间<15秒"),
        ("必须使用统一身份", "可选使用统一身份"),
    ]:
        assert not trade_study._quote_grounded(quote, [original])
        assert trade_study._quote_grounded(original, [original], strict=True)
