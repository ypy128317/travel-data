"""AR 视野标注接口。

给「手机当眼镜」用：小程序拿不到 SLAM，但拿得到手机朝向（罗盘）和位置（GPS）。
只要有景点坐标，就能算出「它在我的哪一侧、多远」，前端把标签按方位贴到屏幕上。

设计原则：
- 只读，不依赖任何外部接口（纯本地计算，断网也能算）
- 不查 cover_image_url（该列在部分环境里不存在，不拿新功能去赌老数据）
- 距离/方位一律后端算好，前端只做「方位差 → 屏幕坐标」的映射
"""

from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Query

from ..database import fetch_all

router = APIRouter(prefix="/api/ai/ar", tags=["ar"])

R_EARTH = 6371000.0

# 八方位中文名，前端标签直接展示
_COMPASS = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"]


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两点间球面距离（米）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(min(1.0, a)))


def _bearing(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """起点看向终点的绝对方位角（0=正北，顺时针 0-360）。"""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lng2 - lng1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _compass_name(deg: float) -> str:
    return _COMPASS[int((deg + 22.5) // 45) % 8]


def _distance_text(meters: float) -> str:
    if meters < 1000:
        return f"{int(round(meters))} 米"
    if meters < 10000:
        return f"{meters / 1000:.1f} 公里"
    return f"{int(round(meters / 1000))} 公里"


@router.get("/nearby")
async def ar_nearby(
    lat: float = Query(..., description="当前纬度 gcj02"),
    lng: float = Query(..., description="当前经度 gcj02"),
    radius: int = Query(50000, ge=200, le=300000, description="搜索半径（米）"),
    limit: int = Query(40, ge=1, le=80),
) -> dict[str, Any]:
    """返回视野可能覆盖到的景点，每个带距离与绝对方位角。

    前端用 (bearing - 手机朝向) 决定它出现在屏幕的哪个位置：
    偏差越小越靠中间，超过半视角就不渲染。
    """
    rows = fetch_all(
        """
        SELECT s.id, s.scenic_name, s.rating_code, s.latitude, s.longitude,
               (SELECT a.area_name FROM areas a WHERE a.id = s.area_id) AS area_name
        FROM scenic_spots s
        WHERE s.status_code = 'active'
          AND s.latitude IS NOT NULL AND s.longitude IS NOT NULL
        """,
        (),
    )

    spots: list[dict[str, Any]] = []
    for r in rows:
        try:
            slat = float(r["latitude"])
            slng = float(r["longitude"])
        except (TypeError, ValueError):
            continue
        meters = _haversine(lat, lng, slat, slng)
        if meters > radius:
            continue
        brg = _bearing(lat, lng, slat, slng)
        spots.append(
            {
                "id": int(r["id"]),
                "name": r["scenic_name"] or "",
                "city": r.get("area_name") or "",
                "rating": r.get("rating_code") or "",
                "lat": slat,
                "lng": slng,
                "distanceMeters": round(meters, 1),
                "distanceText": _distance_text(meters),
                "bearing": round(brg, 1),
                "compass": _compass_name(brg),
            }
        )

    spots.sort(key=lambda x: x["distanceMeters"])
    spots = spots[:limit]

    return {
        "ok": True,
        "origin": {"lat": lat, "lng": lng},
        "radius": radius,
        "count": len(spots),
        "spots": spots,
    }
