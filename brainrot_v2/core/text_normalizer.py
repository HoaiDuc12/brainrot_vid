"""Comprehensive Vietnamese Teencode, Abbreviation, Typo, Loanword & TikTok FYP Safe Normalizer."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path

logger = logging.getLogger(__name__)

CUSTOM_DICT_PATH = Path("assets/custom_dict.json")


class VietnameseTextNormalizer:
    """Fixes Vietnamese slang, abbreviations, typos, English acronyms & TikTok FYP-sensitive words for TTS."""

    # Bộ lọc làm mềm từ nhạy cảm / chửi thề nặng giúp âm thanh TTS KHÔNG bị TikTok bóp tương tác (FYP Shadowban)
    TIKTOK_SAFE_PATTERNS: tuple[tuple[str, str], ...] = (
        (r"\bvãi\s+lồn\b", "vãi chưởng"),
        (r"\bvãi\s+l\b", "vãi chưởng"),
        (r"\bcái\s+lồn\b", "cái quái"),
        (r"\bcon\s+lồn\b", "con giời"),
        (r"\blồn\b", "chưởng"),
        (r"\bđịt\s+mẹ\b", "trời đất"),
        (r"\bđụ\s+mẹ\b", "trời đất"),
        (r"\bđịt\b", "đậu"),
        (r"\bcon\s+cặc\b", "củ cải"),
        (r"\bcái\s+cặc\b", "củ cải"),
        (r"\bcặc\b", "củ cải"),
        (r"\bcc\b", "củ cải"),
        (r"\bđéo\b", "đếch"),
        (r"\bvcl\b", "vãi chưởng"),
        (r"\bvl\b", "vãi chưởng"),
        (r"\bvđ\b", "vãi đạn"),
        (r"\bđm\b", "trời đất"),
        (r"\bđkm\b", "trời đất"),
        (r"\bdkm\b", "trời đất"),
        (r"\bđcm\b", "trời đất"),
        (r"\btự\s+tử\b", "nghĩ quẩn"),
        (r"\btự\s+sát\b", "nghĩ quẩn"),
    )

    SPELLING_CORRECTIONS: tuple[tuple[str, str], ...] = (
        (r"\bxác\s+xuất\b", "xác suất"),
        (r"\bsơ\s+xuất\b", "sơ suất"),
        (r"\bnăng\s+xuất\b", "năng suất"),
        (r"\blãi\s+xuất\b", "lãi suất"),
        (r"\bchỉnh\s+chu\b", "chỉn chu"),
        (r"\bcập\s+nhập\b", "cập nhật"),
        (r"\bxoay\s+sở\b", "xoay xở"),
        (r"\bvô\s+hình\s+chung\b", "vô hình trung"),
        (r"\blãng\s+mạng\b", "lãng mạn"),
        (r"\bsáng\s+lạn\b", "xán lạn"),
        (r"\bgiành\s+riêng\b", "dành riêng"),
        (r"\bđể\s+giành\b", "để dành"),
        (r"\btrân\s+thành\b", "chân thành"),
        (r"\bchân\s+trọng\b", "trân trọng"),
        (r"\bsử\s+lý\b", "xử lý"),
        (r"\bxử\s+dụng\b", "sử dụng"),
        (r"\bsúc\s+ích\b", "xúc xích"),
        (r"\bnhậm\s+nhùi\b", "ngậm ngùi"),
        (r"\bsạo\s+chó\b", "xạo"),
        (r"\bsạo\b", "xạo"),
        (r"\bsài\b", "xài"),
        (r"\bkhong\s+phai\b", "không phải"),
        (r"\bkhong\s+biet\b", "không biết"),
        (r"\bkhong\s+co\b", "không có"),
        (r"\bkhong\s+hiểu\b", "không hiểu"),
        (r"\bkhong\b", "không"),
        (r"\bnguoi\s+yeu\b", "người yêu"),
        (r"\bbinh\s+thuong\b", "bình thường"),
        (r"\bhom\s+nay\b", "hôm nay"),
        (r"\bhom\s+qua\b", "hôm qua"),
        (r"\bngay\s+mai\b", "ngày mai"),
        (r"\blam\s+sao\b", "làm sao"),
        (r"\btai\s+sao\b", "tại sao"),
        (r"\bthe\s+nao\b", "thế nào"),
        (r"\bbao\s+nhieu\b", "bao nhiêu"),
        (r"\bgia\s+dinh\b", "gia đình"),
        (r"\bxin\s+loi\b", "xin lỗi"),
        (r"\bcam\s+on\b", "cảm ơn"),
        (r"\bthat\s+su\b", "thật sự"),
        (r"\bthật\s+su\b", "thật sự"),
        (r"\bduoc\b", "được"),
        (r"\bchong\b", "chồng"),
        (r"\bBo\s*:", "Bố:"),
        (r"\bMe\s*:", "Mẹ:"),
        (r"\bha\s+(con|em|anh|mày|bạn|chị|bố|mẹ)\b", r"hả \1"),
    )

    TYPO_AND_TEENCODE_MAP: tuple[tuple[str, str], ...] = (
        (r"\bkhôg\b", "không"),
        (r"\bkhog\b", "không"),
        (r"\bkôg\b", "không"),
        (r"\bhog\b", "không"),
        (r"\bhong\b", "không"),
        (r"\bhông\b", "không"),
        (r"\bhem\b", "không"),
        (r"\bhẻm\s+(có|biết|hiểu|thích|muốn|chịu|dám)\b", r"không \1"),
        (r"\bđag\b", "đang"),
        (r"\bdag\b", "đang"),
        (r"\bxog\b", "xong"),
        (r"\bcũg\b", "cũng"),
        (r"\bcug\b", "cũng"),
        (r"\bnhưg\b", "nhưng"),
        (r"\bnhug\b", "nhưng"),
        (r"\bnhma\b", "nhưng mà"),
        (r"\bnhm\b", "nhưng mà"),
        (r"\btưởg\b", "tưởng"),
        (r"\bthườg\b", "thường"),
        (r"\bđườg\b", "đường"),
        (r"\btrườg\b", "trường"),
        (r"\btrg\b", "trường"),
        (r"\bgiườg\b", "giường"),
        (r"\bthươg\b", "thương"),
        (r"\bsướg\b", "sướng"),
        (r"\blươg\b", "lương"),
        (r"\bchồg\b", "chồng"),
        (r"\bchẳg\b", "chẳng"),
        (r"\bthằg\b", "thằng"),
        (r"\bthg\b", "thằng"),
        (r"\bbằg\b", "bằng"),
        (r"\brằg\b", "rằng"),
        (r"\bđúg\b", "đúng"),
        (r"\bcùg\b", "cùng"),
        (r"\bbik\b", "biết"),
        (r"\bbít\b", "biết"),
        (r"\bkbiet\b", "không biết"),
        (r"\bkbt\b", "không biết"),
        (r"\bksao\b", "không sao"),
        (r"\bkp\b", "không phải"),
        (r"\bkphai\b", "không phải"),
        (r"\bthik\b", "thích"),
        (r"\bthík\b", "thích"),
        (r"\bthíc\b", "thích"),
        (r"\biu\b", "yêu"),
        (r"\bbùn\b", "buồn"),
        (r"\bmún\b", "muốn"),
        (r"\bchiện\b", "chuyện"),
        (r"\bchx\b", "chưa"),
        (r"\brùi\b", "rồi"),
        (r"\broài\b", "rồi"),
        (r"\broi\b", "rồi"),
        (r"\blun\b", "luôn"),
        (r"\bzậy\b", "vậy"),
        (r"\bzị\b", "vậy"),
        (r"\bdị\b", "vậy"),
        (r"\bsao\s+dậy\b", "sao vậy"),
        (r"\blàm\s+seo\b", "làm sao"),
        (r"\btại\s+seo\b", "tại sao"),
        (r"\bqá\b", "quá"),
        (r"\bwá\b", "quá"),
        (r"\bquớ\b", "quá"),
        (r"\bqtr\b", "quá trời"),
        (r"\bultr\b", "úi trời"),
        (r"\bhôm\s+wa\b", "hôm qua"),
        (r"\bhôm\s+qa\b", "hôm qua"),
        (r"\bđi\s+qa\b", "đi qua"),
        (r"\bukm\b", "ừm"),
        (r"\buhm\b", "ừm"),
        (r"\buk\b", "ừ"),
        (r"\bokela\b", "ô kê la"),
        (r"\bokla\b", "ô kê la"),
        (r"\boke\b", "ô kê"),
        (r"\bok\b", "ô kê"),
        (r"\bhuhu+\b", "hu hu"),
        (r"\bhihi+\b", "hi hi"),
        (r"\bhaha+\b", "ha ha"),
    )

    ABBREVIATION_MAP: tuple[tuple[str, str], ...] = (
        (r"\bae\b", "anh em"),
        (r"\bkh\b", "không"),
        (r"\bko\b", "không"),
        (r"\bk\b", "không"),
        (r"\bhok\b", "không"),
        (r"\bđc\b", "được"),
        (r"\bdc\b", "được"),
        (r"\bđk\b", "được"),
        (r"\bcgai\b", "con gái"),
        (r"\bctrai\b", "con trai"),
        (r"\bbme\b", "bố mẹ"),
        (r"\bbame\b", "ba mẹ"),
        (r"\btno\b", "tụi nó"),
        (r"\bgdinh\b", "gia đình"),
        (r"\bgđ\b", "gia đình"),
        (r"\bgd\b", "gia đình"),
        (r"\bblhđ\b", "bạo lực học đường"),
        (r"\bblhd\b", "bạo lực học đường"),
        (r"\bcccd\b", "căn cước công dân"),
        (r"\bvneid\b", "vi en ai đi"),
        (r"\bvk\b", "vợ"),
        (r"\bny\b", "người yêu"),
        (r"\bnyc\b", "người yêu cũ"),
        (r"\bmn\b", "mọi người"),
        (r"\bmng\b", "mọi người"),
        (r"\bngta\b", "người ta"),
        (r"\bnta\b", "người ta"),
        (r"\bng\b", "người"),
        (r"\bvs\b", "với"),
        (r"\bms\b", "mới"),
        (r"\bmk\b", "mình"),
        (r"\bmik\b", "mình"),
        (r"\bmh\b", "mình"),
        (r"\bbt\b", "bình thường"),
        (r"\bbth\b", "bình thường"),
        (r"\btrc\b", "trước"),
        (r"\bbh\b", "bây giờ"),
        (r"\bbjo\b", "bây giờ"),
        (r"\bbgio\b", "bây giờ"),
        (r"\bhqua\b", "hôm qua"),
        (r"\bhnay\b", "hôm nay"),
        (r"\bngmai\b", "ngày mai"),
        (r"\bntn\b", "như thế nào"),
        (r"\btnao\b", "thế nào"),
        (r"\bcx\b", "cũng"),
        (r"\bnc\b", "nói chuyện"),
        (r"\bns\b", "nói"),
        (r"\bnt\b", "nhắn tin"),
        (r"\blm\b", "làm"),
        (r"\bj\b", "gì"),
        (r"\bgì\s+z\b", "gì vậy"),
        (r"\bsao\s+z\b", "sao vậy"),
        (r"\bđt\b", "điện thoại"),
        (r"\bđth\b", "điện thoại"),
        (r"\bsđt\b", "số điện thoại"),
        (r"\bsdt\b", "số điện thoại"),
        (r"\bstk\b", "số tài khoản"),
        (r"\bcmt\b", "bình luận"),
        (r"\bib\b", "nhắn tin"),
        (r"\brep\b", "trả lời"),
        (r"\bacc\b", "tài khoản"),
        (r"\bavt\b", "ảnh đại diện"),
        (r"\bstt\b", "trạng thái"),
        (r"\bfl\b", "theo dõi"),
        (r"\bunfl\b", "hủy theo dõi"),
        (r"\bsn\b", "sinh nhật"),
        (r"\bsv\b", "sinh viên"),
        (r"\bhs\b", "học sinh"),
        (r"\bgv\b", "giáo viên"),
        (r"\bnv\b", "nhân viên"),
        (r"\bcty\b", "công ty"),
        (r"\bđh\b", "đại học"),
        (r"\bmxh\b", "mạng xã hội"),
        (r"\btphcm\b", "thành phố hồ chí minh"),
        (r"\bhcm\b", "hồ chí minh"),
        (r"\bhn\b", "hà nội"),
        (r"\bsg\b", "sài gòn"),
        (r"\bvn\b", "việt nam"),
        (r"\btq\b", "trung quốc"),
        (r"\bhq\b", "hàn quốc"),
        (r"\bđhs\b", "chẳng hiểu sao"),
        (r"\bdhs\b", "chẳng hiểu sao"),
        (r"\bcmnl\b", "luôn rồi"),
        (r"\bđ\b", "đếch"),
    )

    LOANWORD_PHONETICS: tuple[tuple[str, str], ...] = (
        (r"\bcheck\s+var\b", "chếch va"),
        (r"\bred\s*flag\b", "rét phờ lác"),
        (r"\bgreen\s*flag\b", "gờ rin phờ lác"),
        (r"\boverthinking\b", "âu vơ thinh kinh"),
        (r"\bmanifest\b", "ma ni phét"),
        (r"\bhealing\b", "hiu linh"),
        (r"\bthreads\b", "thờ rét"),
        (r"\bthread\b", "thờ rét"),
        (r"\btiktok\b", "tíc tóc"),
        (r"\bfacebook\b", "phây búc"),
        (r"\bfb\b", "phây búc"),
        (r"\bzalo\b", "da lô"),
        (r"\bmessenger\b", "mét sen giơ"),
        (r"\bmess\b", "mét"),
        (r"\binstagram\b", "in ta gờ ram"),
        (r"\big\b", "in ta gờ ram"),
        (r"\byoutube\b", "diu túp"),
        (r"\bytb\b", "diu túp"),
        (r"\bbts\b", "bi ti ét"),
        (r"\bpov\b", "pi ô vi"),
        (r"\bkpi\b", "kây pi ai"),
        (r"\botp\b", "ô tê pê"),
        (r"\bceo\b", "xi i ô"),
        (r"\bconcert\b", "con sớt"),
        (r"\bidol\b", "ai đồ"),
        (r"\bscam\b", "lừa đảo"),
        (r"\bbill\b", "biu"),
        (r"\bpeak\b", "píc"),
        (r"\bdouble\b", "đắp bồ"),
        (r"\bfeedback\b", "phít bách"),
        (r"\bcrush\b", "cờ rớt"),
        (r"\bghost\b", "gốt"),
        (r"\btoxic\b", "tóc xích"),
        (r"\btrap\b", "tráp"),
        (r"\bflex\b", "phờ lếch"),
        (r"\bslay\b", "sờ lây"),
        (r"\bchill\b", "chiu"),
        (r"\bvibe\b", "vai"),
        (r"\bpass\b", "pát"),
        (r"\binbox\b", "in bóc"),
        (r"\border\b", "o đờ"),
        (r"\bfull\b", "phun"),
        (r"\bsize\b", "sai"),
        (r"\bsale\b", "sêu"),
        (r"\bblock\b", "bờ lốc"),
        (r"\bstory\b", "sờ to ri"),
        (r"\bcontent\b", "con ten"),
        (r"\bdrama\b", "đờ ra ma"),
        (r"\bbro\b", "bờ rô"),
        (r"\breal\b", "riu"),
        (r"\bfake\b", "phếch"),
        (r"\bles\b", "lét"),
    )

    @classmethod
    def load_custom_dict(cls, dict_path: Path = CUSTOM_DICT_PATH) -> dict[str, str]:
        if not dict_path.exists():
            return {}
        try:
            data = json.loads(dict_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip()}
        except Exception as exc:
            logger.debug("Không đọc được custom_dict.json: %s", exc)
        return {}

    @classmethod
    def save_custom_dict(cls, mapping: dict[str, str], dict_path: Path = CUSTOM_DICT_PATH) -> None:
        dict_path.parent.mkdir(parents=True, exist_ok=True)
        clean = {str(k).strip().lower(): str(v).strip() for k, v in mapping.items() if str(k).strip()}
        dict_path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def normalize(
        cls,
        text: str,
        custom_dict_path: Path = CUSTOM_DICT_PATH,
        tiktok_safe: bool = True,
    ) -> str:
        """Full pipeline: Unicode NFC -> Strip emoticons -> Numbers -> Custom Dict -> TikTok Safe -> Slang & Phonetics."""
        if not text:
            return ""

        s = unicodedata.normalize("NFC", text)
        s = re.sub(r"https?://\S+", " ", s)
        s = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]", "", s)

        s = re.sub(r"[=:;xX][-^']*[)DdpP(vV/\\|3]{2,}", " ", s)
        s = re.sub(r"=\)+|:\)+|-\)+|\(\(:|:\(+|\^\^|T_T|-_-", " ", s)
        s = re.sub(r"([a-zA-Zà-ỹÀ-Ỹ])\1{2,}", r"\1", s)

        s = re.sub(
            r"[^\w\s,.?!:;àáảãạăắằẳẵặâấầẩẫậèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợ"
            r"ùúủũụưứừửữựỳýỷỹỵđÀÁẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬÈÉẺẼẸÊẾỀỂỄỆÌÍỈĨỊÒÓỎÕỌÔỐỒỔỖỘ"
            r"ƠỚỜỞỠỢÙÚỦŨỤƯỨỪỬỮỰỲÝỶỸỴĐ%/-]",
            " ",
            s,
        )

        s = re.sub(r"\b2[kK](\d)\b", r"hai nghìn không trăm lẻ \1", s)
        s = re.sub(r"\b(\d+)\s*tr\s*(\d+)\b", r"\1 triệu \2", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*tr\b", r"\1 triệu", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*củ\b", r"\1 triệu", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*cành\b", r"\1 nghìn", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*[kK]\b", r"\1 nghìn", s)
        s = re.sub(r"\b(\d+)\s*m\s*(\d{1,2})\b", r"\1 mét \2", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*h\s*(\d{1,2})\b", r"\1 giờ \2", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*h\b", r"\1 giờ", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*p\b", r"\1 phút", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s*/\s*(\d+)\b", r"\1 trên \2", s)
        s = re.sub(r"(\d+)\s*%", r"\1 phần trăm", s)

        user_map = cls.load_custom_dict(custom_dict_path)
        for k, v in user_map.items():
            s = re.sub(rf"\b{re.escape(k)}\b", v, s, flags=re.IGNORECASE)

        if tiktok_safe:
            for pat, rep in cls.TIKTOK_SAFE_PATTERNS:
                s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        # Ngữ cảnh thông minh cho "ck" (chuyển khoản vs chồng)
        s = re.sub(r"\bchuyển\s+ck\b", "chuyển khoản", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(stk|nhận|tiền|bill)\s+ck\b", r"\1 chuyển khoản", s, flags=re.IGNORECASE)
        s = re.sub(r"\bck\s+(\d+|tiền|trước|trc|full|cọc|nhé|nha|ạ)\b", r"chuyển khoản \1", s, flags=re.IGNORECASE)
        s = re.sub(r"\bck\b", "chồng", s, flags=re.IGNORECASE)

        s = re.sub(r"\b(nha|nhé|chào|ơi|ơn|của|cho)\s+b\b", r"\1 bạn", s, flags=re.IGNORECASE)
        s = re.sub(r"\bb\s+(ơi|à|ạ|nhé|nha)\b", r"bạn \1", s, flags=re.IGNORECASE)

        has_m_pronoun = bool(re.search(r"\bm\b", s, flags=re.IGNORECASE))
        if has_m_pronoun and re.search(r"\bt\b", s, flags=re.IGNORECASE):
            s = re.sub(r"\bt\b", "tao", s, flags=re.IGNORECASE)
            s = re.sub(r"\bm\b", "mày", s, flags=re.IGNORECASE)
        else:
            s = re.sub(r"\b(ý|mẹ|bố|ba|nhà|bạn|của|cho|lớp)\s+t\b", r"\1 tôi", s, flags=re.IGNORECASE)
            s = re.sub(
                r"\bt\s+(thấy|nghĩ|nói|bảo|cũng|không|ko|k|đang|mới|sợ|chịu|biết|muốn|có|thừa)\b",
                r"tôi \1",
                s,
                flags=re.IGNORECASE,
            )

        s = re.sub(
            r"\b(xong|biết|hiểu|thấy|đi|về|ăn|ngủ|mua|bán|làm|nói|hết|quá|lắm|luôn|được|đc|đúng|xạ)\s+r\b",
            r"\1 rồi",
            s,
            flags=re.IGNORECASE,
        )

        for pat, rep in cls.TYPO_AND_TEENCODE_MAP:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        for pat, rep in cls.ABBREVIATION_MAP:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        for pat, rep in cls.SPELLING_CORRECTIONS:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        for pat, rep in cls.LOANWORD_PHONETICS:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)

        s = re.sub(r"\s+([,.?!:;])", r"\1", s)
        s = re.sub(r"([,.?!:;]){2,}", r"\1", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s
