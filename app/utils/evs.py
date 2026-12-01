"""EVS ``say`` (0x01) speaker (AVA), expression (EXP), and display flag mappings.

Parameter layout for EVS function ``0x01`` (``say(p0, p1, p2)``):
- ``p0``:
  - ``p0 & 0x0FFF``: Speaker / avatar ID (``ava_id``).
    - ``0``: Narration / no speaker (ナレーション).
    - ``1..95``: Official speaker table in ``EBOOT`` rodata
      (``0x001B391C..0x001B3E40``) and developer test script ``f000.evs``.
      - ``51..61``: Flashback variants (回想).
      - ``62..66``: Silhouette variants (シンジ/アスカ/レイ/トウジ/カヲルの影).
    - ``1100``, ``2100``: Dynamic pilot speaker slots used in battle events
      (e.g. ``bs088.evs``, ``f000.evs``).
- ``p1``:
  - ``p1 & 0x00FF``: Expression / portrait ID (``exp_id``).
    - ``0``: No portrait / keep default.
    - ``1..26``: Standard portraits mapped 1-to-1 to
      ``USRDIR/face/f{ava_id:02d}_{exp_id:02d}.har``.
    - ``31..47``: Pilot battle cockpit portraits mapped 1-to-1 to
      ``USRDIR/btface/p{ava_id:02d}_{exp_id:02d}.har`` (for ``ava_id`` in
      ``1, 2, 3, 13, 15`` and dynamic pilot slots ``1100, 2100``).
  - ``p1 & ~0x00FF``: Display / presentation bitmask flags:
    - ``0x000100``: Large portrait (``f000.evs``: ``エロテスト（大）``).
    - ``0x000200``: Command / battle portrait modifier (paired with ``0x0400``/``0x0800``).
    - ``0x000400``: Portrait slot A (dual/comm portrait position).
    - ``0x000800``: Portrait slot B (dual/comm portrait position).
    - ``0x001000``: ``NO_AVATAR`` (hide portrait).
    - ``0x002000``: ``NO_AVATAR_AND_MESSAGE_BOX`` (hide portrait & message box).
    - ``0x004000``: ``NO_AUDIO`` (suppress voice playback).
    - ``0x008000``: ``NO_CROSSFADE`` (instant expression switch, ``f000.evs``).
    - Higher bits (``0x010000``, ``0x040000``, ``0x100000``, ``0x200000``):
      preserved as hex flags when present.
- ``p2``: Voice / audio clip ID.
"""

from __future__ import annotations

from app.parser.tools.evs import FUNCTION_SAY_PARAMS

AVATAR_ID_MASK = 0x0FFF
EXPRESSION_ID_MASK = 0x00FF
EXPRESSION_FLAG_MASK = ~EXPRESSION_ID_MASK

# Official Japanese speaker names from EBOOT rodata (0x001B391C..0x001B3E40)
# and developer test script event/f000.evs.
AVATAR_NAMES_JA: dict[int, str] = {
    0: "ナレーション",
    1: "碇シンジ",
    2: "惣流・アスカ・ラングレー",
    3: "綾波レイ",
    4: "葛城ミサト",
    5: "碇ゲンドウ",
    6: "冬月コウゾウ",
    7: "赤木リツコ",
    8: "伊吹マヤ",
    9: "日向マコト",
    10: "青葉シゲル",
    11: "加持リョウジ",
    12: "洞木ヒカリ",
    13: "鈴原トウジ",
    14: "相田ケンスケ",
    15: "渚カヲル",
    16: "ペンペン",
    17: "男性スタッフ",
    18: "女性スタッフ",
    19: "店員",
    20: "キール・ローレンツ",
    21: "時田シロウ",
    22: "碇ユイ",
    23: "女子アナ",
    24: "テレビタレント",
    25: "ケンスケの父",
    26: "トウジの妹",
    27: "介護スタッフ",
    28: "精神科医",
    29: "幼子の母",
    30: "赤木ナオコ（回想）",
    31: "クラスの女子１",
    32: "クラスの女子２",
    33: "クラスの女子３",
    34: "アナウンス",
    35: "加藤テルオ",
    36: "委員会Ａ",
    37: "委員会Ｂ",
    38: "委員会Ｃ",
    39: "委員会Ｄ",
    40: "［０２］",
    41: "［０３］",
    42: "［０４］",
    43: "［０５］",
    44: "［０６］",
    45: "［０９］",
    46: "戦自隊員",
    47: "無線音声",
    48: "館内アナウンス",
    49: "女友達",
    50: "松代職員",
    51: "碇シンジ（回想）",
    52: "葛城ミサト（回想）",
    53: "碇ゲンドウ（回想）",
    54: "冬月コウゾウ（回想）",
    55: "赤木リツコ（回想）",
    56: "伊吹マヤ（回想）",
    57: "日向マコト（回想）",
    58: "青葉シゲル（回想）",
    59: "碇ユイ（回想）",
    60: "［０１］",
    61: "相田ケンスケ（回想）",
    62: "シンジの影",
    63: "アスカの影",
    64: "レイの影",
    65: "トウジの影",
    66: "カヲルの影",
    67: "？？？",
    68: "？？？",
    69: "？？？",
    70: "避難アナウンス",
    71: "赤木ナオコ",
    72: "街頭アナウンス",
    73: "司会者",
    74: "教師",
    75: "校内放送",
    76: "受付人",
    77: "看護師",
    78: "少女",
    79: "テレビＣＭ",
    80: "宅配人",
    81: "管制員",
    82: "海軍士官",
    83: "諜報部員",
    84: "留守電アナウンス",
    85: "阿南カズキ",
    86: "大坪タダミツ",
    87: "島木ミキオ",
    88: "魚住ヨウジ",
    89: "ローディ",
    90: "惣流・キョウコ・ツェッペリン",
    91: "全員",
    92: "非常電話アナウンス",
    93: "街頭テレビ",
    94: "トウジの母",
    95: "六分儀ゲンドウ",
    1100: "パイロット枠Ａ（トウジ）",
    2100: "パイロット枠Ｂ（カヲル）",
}

COMMON_EXPRESSION_NAMES_JA: dict[int, str] = {
    1: "通常",
    2: "怒り",
    3: "悲しみ",
    4: "笑い",
    5: "真剣",
    6: "発情",
    7: "困惑",
    8: "驚き",
    9: "落ち込み",
    20: "影・黒",
    21: "影・青空",
    22: "影・赤空",
    23: "影・水面",
    24: "影・アート１",
    25: "影・アート２",
    26: "影・アート３",
}

SILHOUETTE_EXPRESSION_NAMES_JA: dict[int, str] = {
    1: "通常",
    2: "怒り",
    3: "悲しみ",
    4: "笑い",
    5: "真剣",
    6: "発情",
    7: "困惑",
}

BATTLE_EXPRESSION_NAMES_JA: dict[int, str] = {
    31: "Ｐ普通",
    32: "Ｐ真剣",
    33: "Ｐダメージ",
    34: "Ｐ俯き",
    35: "Ｐ雄叫び",
    36: "Ｐダメージ制服",
    37: "Ｐ俯き制服",
}

# Per-character special outfit / flashback expressions from f000.evs & face/*.har
CHARA_EXPRESSION_OVERRIDES_JA: dict[int, dict[int, str]] = {
    1: {
        10: "プラグスーツ普通",
        11: "プラグスーツ真剣",
        12: "回想悲しみ",
        15: "制服コネクター通常",
        16: "赤プラグスーツ通常",
    },
    2: {
        10: "プラグスーツ普通",
        11: "プラグスーツ真剣",
        12: "サマードレス普通",
        13: "サマードレス笑い",
        14: "サマードレス怒り",
    },
    3: {
        10: "プラグスーツ普通",
        11: "プラグスーツ真剣",
        12: "ハダカ普通",
    },
    4: {
        10: "回想普通",
        11: "回想悲しみ",
    },
    7: {
        10: "私服通常",
        11: "私服怒り",
        12: "私服悲しみ",
        13: "私服笑い",
        14: "私服真剣",
        15: "私服発情",
        16: "私服困惑",
        17: "私服驚き",
        18: "回想普通",
        19: "回想普通",
    },
    8: {
        10: "回想普通",
        11: "回想笑い",
        12: "回想発情",
        13: "私服通常",
    },
    9: {
        10: "回想笑い",
        11: "回想発情",
    },
    10: {
        12: "私服通常",
    },
    13: {
        10: "プラグスーツ普通",
        11: "プラグスーツ真剣",
        12: "回想怒り",
    },
    15: {
        10: "プラグスーツ普通",
        11: "プラグスーツ真剣",
        30: "影・黒（複製）",
    },
    16: {
        10: "ネガポジ驚き",
    },
    # Flashback avatar IDs reuse the same expression IDs as their base characters
    51: {12: "回想悲しみ"},
    52: {10: "回想普通", 11: "回想悲しみ"},
    55: {18: "回想普通", 19: "回想普通"},
    56: {10: "回想普通", 11: "回想笑い", 12: "回想発情"},
    57: {10: "回想笑い", 11: "回想発情"},
    1100: {10: "プラグスーツ普通", 11: "プラグスーツ真剣"},
    2100: {10: "プラグスーツ普通", 11: "プラグスーツ真剣"},
}

PILOT_AVATAR_IDS = {1, 2, 3, 13, 15, 1100, 2100}
SILHOUETTE_AVATAR_IDS = {62, 63, 64, 65, 66}

SAY_FLAG_LABELS: tuple[tuple[int, str], ...] = (
    (0x000100, "LARGE_AVATAR"),
    (0x000200, "FLAG_0x0200"),
    (0x000400, "PORTRAIT_SLOT_A"),
    (0x000800, "PORTRAIT_SLOT_B"),
    (0x001000, "NO_AVATAR"),
    (0x002000, "NO_AVATAR_AND_MESSAGE_BOX"),
    (0x004000, "NO_AUDIO"),
    (0x008000, "NO_CROSSFADE"),
)


def decode_say_flags(exp_param: int) -> list[str]:
    """Decode high-bit display flags from ``say`` parameter ``p1``."""
    remaining = exp_param & EXPRESSION_FLAG_MASK
    flags: list[str] = []
    for bit, label in SAY_FLAG_LABELS:
        if remaining & bit:
            flags.append(label)
            remaining &= ~bit
    if remaining:
        flags.append(f"FLAG_0x{remaining:X}")
    return flags


def get_avatar_and_exp(avatar_param: int, exp_param: int) -> tuple[str | None, str | None]:
    """Legacy English lookup with corrected ``0xFF`` expression bitmask."""
    avatar = avatar_param & AVATAR_ID_MASK
    expression = exp_param & EXPRESSION_ID_MASK

    avatar_name = None
    expression_name = None

    for name, data in FUNCTION_SAY_PARAMS.items():
        if data["id"] == avatar:
            avatar_name = name
            for expr_name, expr_id in data["expression"].items():
                if expr_id == expression:
                    expression_name = expr_name
                    break
            break

    return avatar_name, expression_name


def get_avatar_and_exp_ja(
    avatar_param: int, exp_param: int
) -> tuple[str, str | None, list[str]]:
    """Resolve official Japanese speaker name, expression name, and display flags."""
    ava_id = avatar_param & AVATAR_ID_MASK
    exp_id = exp_param & EXPRESSION_ID_MASK
    flags = decode_say_flags(exp_param)

    avatar_name = AVATAR_NAMES_JA.get(ava_id, f"不明({ava_id})")

    expression_name: str | None = None
    if exp_id == 0:
        expression_name = None
    elif ava_id in SILHOUETTE_AVATAR_IDS:
        expression_name = SILHOUETTE_EXPRESSION_NAMES_JA.get(exp_id, f"表情({exp_id})")
    elif exp_id in CHARA_EXPRESSION_OVERRIDES_JA.get(ava_id, {}):
        expression_name = CHARA_EXPRESSION_OVERRIDES_JA[ava_id][exp_id]
    elif ava_id in PILOT_AVATAR_IDS and exp_id >= 31:
        expression_name = BATTLE_EXPRESSION_NAMES_JA.get(exp_id, f"Ｐ表情({exp_id})")
    elif exp_id in COMMON_EXPRESSION_NAMES_JA:
        expression_name = COMMON_EXPRESSION_NAMES_JA[exp_id]
    else:
        expression_name = f"表情({exp_id})"

    return avatar_name, expression_name, flags


def format_evs_context(entry_type: int, parameters: list[int]) -> str:
    """Format a human-readable ParaTranz context block for an EVS entry."""
    if entry_type == 0x01 and len(parameters) >= 2:
        avatar_name, expression_name, flags = get_avatar_and_exp_ja(
            parameters[0], parameters[1]
        )
        lines = [f"AVA: {avatar_name}"]
        if expression_name is not None:
            lines.append(f"EXP: {expression_name}")
        if flags:
            lines.append(f"FLAG: {', '.join(flags)}")
        return "\n".join(lines)
    if entry_type == 0x95:
        return "TYPE: 選択肢 (function_149)"
    return f"TYPE: function_{entry_type}"
