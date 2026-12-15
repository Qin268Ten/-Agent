"""Query 预清洗第 1-4 步（纯代码层）：去噪、语言检测、长度校验、敏感词过滤。"""
import re
from dataclasses import dataclass

from core.logging_setup import get_logger

logger = get_logger("preprocess")

# ---- Config ----
MIN_QUERY_LEN = 10        # 最短有效 Query 字符数（太短无法提取要素）
MAX_QUERY_LEN = 2000      # 最长有效 Query 字符数（防 Prompt 注入/超长文本）
WHITESPACE_PATTERN = re.compile(r"\s+")  # 空白压缩
# 去噪：仅保留中英文、数字、常用标点与空白，其余（emoji/特殊符号/零宽字符）移除
NOISE_PATTERN = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9\s，。！？、；：,.!?;:()（）\-—/@]")
# 非中英文文字：日文假名、韩文谚文、西里尔、阿拉伯
NON_CN_EN_PATTERN = re.compile(r"[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff]")
HAS_CN_OR_EN_PATTERN = re.compile(r"[\u4e00-\u9fffA-Za-z]")

# ---- 数据区（非 Config）：敏感词黑名单（最小示例表，生产环境替换为完整本地词表） ----
SENSITIVE_WORDS = ("赌博", "毒品", "色情", "暴力", "枪支", "诈骗", "爆炸物")


@dataclass
class PreprocessResult:
    ok: bool
    cleaned_query: str = ""
    reason: str = ""


def clean_query(raw: str) -> str:
    """[1 去噪] 移除非中英文/数字/常用标点字符并压缩空白。"""
    text = NOISE_PATTERN.sub("", raw or "")
    return WHITESPACE_PATTERN.sub(" ", text).strip()


def check_language(text: str) -> str:
    """[2 语言检测] 仅放行中文/英文；通过返回空串，否则返回拒绝原因。"""
    if NON_CN_EN_PATTERN.search(text) or not HAS_CN_OR_EN_PATTERN.search(text):
        return "仅支持中文或英文输入"
    return ""


def check_query_length(text: str) -> str:
    """[3 长度校验] 需在 MIN_QUERY_LEN–MAX_QUERY_LEN 之间；通过返回空串。"""
    if len(text) < MIN_QUERY_LEN:
        return f"输入过短（少于 {MIN_QUERY_LEN} 字符），无法提取旅行要素"
    if len(text) > MAX_QUERY_LEN:
        return f"输入过长（超过 {MAX_QUERY_LEN} 字符），请精简后重试"
    return ""


def check_sensitive_words(text: str) -> str:
    """[4 敏感词过滤] 命中本地黑名单返回拒绝原因。"""
    lowered = text.lower()
    for word in SENSITIVE_WORDS:
        if word in lowered:
            return "输入包含敏感词，已拒绝处理"
    return ""


def preprocess_query(raw: str) -> PreprocessResult:
    """按顺序执行 去噪 → 语言 → 长度 → 敏感词，任一不通过即拒绝。"""
    cleaned = clean_query(raw)
    # 语言检测用原始输入：去噪会移除假名/韩文等非中英文字符，若不看原文会漏判
    lang_reason = check_language(raw) or check_language(cleaned)
    if lang_reason:
        result = PreprocessResult(ok=False, cleaned_query=cleaned, reason=lang_reason)
    else:
        result = PreprocessResult(ok=True, cleaned_query=cleaned)
        for check in (check_query_length, check_sensitive_words):
            reason = check(cleaned)
            if reason:
                result = PreprocessResult(ok=False, cleaned_query=cleaned, reason=reason)
                break
    logger.info(
        "query_clean | ok=%s | raw=%r | cleaned=%r | reason=%s",
        result.ok, raw, result.cleaned_query, result.reason or "无",
    )
    return result
