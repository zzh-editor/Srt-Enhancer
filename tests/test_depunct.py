import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from enhance import step_depunct


def run(*texts):
    segs = [{"text": t} for t in texts]
    out = step_depunct(segs, {})
    return [s["text"] for s in out]


def test_latin_punct_cjk():
    """英文语气词后的逗号接中文时必须清理：OK,我们 → OK 我们。"""
    assert run("OK,我们这个时候先把这个模型") == ["OK 我们这个时候先把这个模型"]
    assert run("OK,把 Tool") == ["OK 把 Tool"]
    # 英文词后其他半角标点同样清理
    assert run("yes!好的") == ["yes 好的"]


def test_number_thousand_separator_kept():
    """数字千分位逗号不能被误删：3,500 个。"""
    assert run("大概有3,500 个") == ["大概有3,500 个"]


def test_latin_to_latin_untouched():
    """纯拉丁之间的标点不受影响：C++, A/B。"""
    assert run("A/B test") == ["A/B test"]


def test_cjk_trailing_punct_stripped():
    """中文后尾随逗号仍清理（回归既有行为）。"""
    assert run("OK,基本上,") == ["OK 基本上"]


def test_ok_trailing_punct_latin_only():
    """拉丁词尾的逗号（无中文跟随）保持不变，depunct 只处理 CJK 邻接。"""
    assert run("OK,") == ["OK,"]


def test_cjk_cue_trailing_punct_after_latin_or_digit():
    """中文 cue 的行尾标点不能因为前一个字是拉丁字母或数字就漏掉。"""
    assert run("只能应用于简单的 Damped Spring Harmonic,") == [
        "只能应用于简单的 Damped Spring Harmonic"
    ]
    assert run("那属于六分之 delta,") == ["那属于六分之 delta"]
    assert run("这是一个 1-2-2-1。") == ["这是一个 1-2-2-1"]
    assert run("乘二阶导乘一半的 dt。") == ["乘二阶导乘一半的 dt"]


def test_cjk_cue_leading_punct_stripped():
    """中文 cue 的行首标点同样清理。"""
    assert run("，然后我们继续") == ["然后我们继续"]


def test_pure_code_cue_keeps_ascii_punct():
    """纯代码行不套中文行尾规则，避免破坏行尾 ASCII 标点。"""
    assert run("print(x);") == ["print(x);"]
    assert run("详见 Visuals.py.") == ["详见 Visuals.py"]
