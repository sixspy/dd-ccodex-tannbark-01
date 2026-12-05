"""业务不变量与校验。"""
from __future__ import annotations


class RuleError(Exception):
    """可预期业务拒绝。"""


class PermError(PermissionError):
  pass


def require_text(value: str, label: str, min_len: int = 1, max_len: int = 120) -> str:
    v = (value or "").strip()
    if len(v) < min_len:
        raise RuleError(f"{label}不能为空")
    if len(v) > max_len:
        raise RuleError(f"{label}过长")
    return v


def require_positive(n: float, label: str) -> float:
    try:
        x = float(n)
    except (TypeError, ValueError) as exc:
        raise RuleError(f"{label}须为数字") from exc
    if x <= 0:
        raise RuleError(f"{label}须大于零")
    return x


def require_non_negative(n: float, label: str) -> float:
    try:
        x = float(n)
    except (TypeError, ValueError) as exc:
        raise RuleError(f"{label}须为数字") from exc
    if x < 0:
        raise RuleError(f"{label}不能为负")
    return x


# 浸酸 pH 合理区间（演示口径）
PICKLE_PH_MIN = 1.8
PICKLE_PH_MAX = 3.2

# 厚度检选合格带（毫米）
GAUGE_THICK_MIN = 0.9
GAUGE_THICK_MAX = 1.6

# 未封存鞣液禁止正式结批
LIQUOR_MUST_SEAL_FOR_FORMAL = True

# 厚度不合格禁止裁样发运扣面积
GAUGE_MUST_PASS_FOR_CUT = True

# ===========================================================================
# tb_f01 / tannbark-01 · 浸灰钟点门禁口径（取舍段，写死，择一不得混用）
# ---------------------------------------------------------------------------
# 落库正确性口径只采用【甲路径 A】：
#   浸灰钟点核验 与 正式开鼓投剂写入（tan_batches 正式开鼓行 +
#   lime_dose_cards 升正投剂戳 + lime_cards 状态 + 鞣槽状态）捆进同一个
#   SQLite 事务；钟点未满 -> RuleError 并回滚，正式区不增行。
# 【乙路径 B】（先写影子投剂匣、正式开鼓栏保持原样、随后服务端原子迁入）
#   明确不采用：代码中不得出现影子匣表/异步迁入，测试对此反向钉死。
# ===========================================================================
LIME_CLOCK_GATE_PATH = "A"
LIME_CLOCK_MUST_FULL_BEFORE_DRUM = True
LIME_CLOCK_REQUIRED_DEFAULT_HOURS = 24.0
# 钟点比较容差（小时），避免浮点/微秒抖动误判
LIME_CLOCK_EPS_HOURS = 1e-6
# 争用键（业务名）与 mutex_locks.kind
LIME_DOSE_CARD_CONTENTION_KEY = "浸灰投剂卡"
LIME_DOSE_CARD_LOCK_KIND = "lime_dose_card"


def lime_clock_shortfall_message(elapsed_hours: float, required_hours: float,
                                 remaining_hours: float) -> str:
    """统一的未满钟点拒绝文案（两端闸口共用，保证页面/接口口径一致）。"""
    return (
        f"浸灰钟点未满：已浸灰 {elapsed_hours:.2f}h / 规定 {required_hours:.1f}h，"
        f"尚差 {remaining_hours:.2f}h，禁止投鞣剂开鼓（tannbark-01 甲路径同事务闸）"
    )