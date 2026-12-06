"""Conservative recognition of labels on physical sample bottles."""
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import MonitoringSite, WATER_CODES, WaterCategory

CATEGORIES = {prefix: category for category, prefix in WATER_CODES.items()}
CONVENTIONAL = re.compile(
    r"(?P<year>[0-9]{4})(?P<month>[0-9]{2})(?P<marker>DB|DX|FS|WT)"
    r"(?P<tail>[A-Za-z0-9][^\r\n]*)", re.ASCII | re.IGNORECASE,
)
EXPONENT = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?[Ee][+-]?[0-9]+", re.ASCII)
DELIMITERS = "-_/"


def normalize_code(raw: str) -> str:
    return raw.translate(str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))


def recognize(db: Session, raw: str, separated: bool, blind: bool = False, *, lock: bool = False,
              catalog: dict[tuple[str, str], list[MonitoringSite]] | None = None) -> dict:
    code = raw.strip()
    result = {"category": "", "site_id": None, "site_name": "", "site_code": "",
              "year_month": "", "marker": "", "suffix": "", "status": "编号格式未知"}
    if EXPONENT.fullmatch(code):
        return {**result, "status": "疑似 Excel 科学计数法，请核对瓶身原编号"}
    match = CONVENTIONAL.fullmatch(code)
    valid_month = match and int(match["year"]) > 0 and 1 <= int(match["month"]) <= 12
    if separated:
        if re.fullmatch(r"[0-9]{20}", code):
            return {**result, "category": WaterCategory.SURFACE, "status": "已辅助识别类别，点位待核对"}
        if valid_month and match["marker"].upper() == "DX":
            return {**result, "category": WaterCategory.GROUND, "marker": "DX",
                    "status": "已辅助识别类别，点位待核对"}
        return result
    if not match:
        return result
    if not valid_month:
        return {**result, "status": "编号月份无效，请人工核对"}

    marker = match["marker"].upper()
    result.update(marker=marker, year_month=match["year"] + "-" + match["month"])
    if marker == "WT":
        tail = re.fullmatch(r"[A-Za-z0-9]+(?P<suffix>[-_/].+)?", match["tail"], re.ASCII)
        if tail:
            result["suffix"] = tail["suffix"] or ""
        return {**result, "status": "委托编号，水样类别及点位待核对"}

    category = CATEGORIES[marker]
    result["category"] = category
    if blind:
        return {**result, "status": "已识别水样类别，盲样未关联点位"}

    tail = match["tail"]
    # Include every exact interpretation before choosing; an inactive match still makes the label ambiguous.
    candidates = [tail] + [tail[:index] for index, character in enumerate(tail)
                           if character in DELIMITERS and 0 < index < len(tail) - 1]
    codes = {item.upper() for item in candidates}
    if catalog is None:
        query = select(MonitoringSite).where(
            MonitoringSite.category == category, func.upper(MonitoringSite.code).in_(codes)
        ).order_by(MonitoringSite.id)
        if lock:
            query = query.with_for_update(read=True).execution_options(populate_existing=True)
        sites = list(db.scalars(query))
    else:
        sites = [site for code in codes for site in catalog.get((category, code), ())]
    if len(sites) > 1:
        return {**result, "status": "点位代码存在多种解释，请人工核对"}
    if not sites:
        return {**result, "status": "已识别水样类别，点位未登记"}
    site = sites[0]
    result.update(site_code=marker + site.code, suffix=tail[len(site.code):])
    if not site.active:
        return {**result, "status": "点位已停用，请人工核对"}
    return {**result, "site_id": str(site.id), "site_name": site.name, "status": "点位已匹配"}
