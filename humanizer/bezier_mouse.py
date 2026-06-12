# -*- coding: utf-8 -*-
"""
贝塞尔曲线鼠标移动引擎 (Task 3.1)
生成平滑、带随机抖动的鼠标移动轨迹, 避免鼠标坐标瞬间跳转。
"""

import math
import random
import time
from typing import List, Tuple

from utils.logger import log

# 条件导入
try:
    from pynput.mouse import Controller as MouseController
    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False


def _bezier_point(t: float, control_points: List[Tuple[float, float]]) -> Tuple[float, float]:
    """计算贝塞尔曲线上参数 t 处的点 (De Casteljau 算法)"""
    points = [list(p) for p in control_points]
    n = len(points)
    for _ in range(1, n):
        for i in range(n - 1):
            points[i][0] = (1 - t) * points[i][0] + t * points[i + 1][0]
            points[i][1] = (1 - t) * points[i][1] + t * points[i + 1][1]
    return tuple(points[0])


def _generate_control_points(
    start: Tuple[int, int],
    end: Tuple[int, int],
) -> List[Tuple[float, float]]:
    """生成贝塞尔控制点 (3-4 个点), 包含随机偏移模拟人类手腕抖动"""
    points: List[Tuple[float, float]] = [
        (float(start[0]), float(start[1])),
    ]

    # 中间控制点: 在起点和终点连线的法线方向偏移
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    distance = math.hypot(dx, dy)

    if distance < 20:
        # 短距离: 直线移动
        points.append((float(end[0]), float(end[1])))
        return points

    # 法线方向单位向量
    if distance > 0:
        nx = -dy / distance
        ny = dx / distance
    else:
        nx, ny = 0, 0

    mid_x = (start[0] + end[0]) / 2
    mid_y = (start[1] + end[1]) / 2

    # 偏移量: 距离的 15%-35%, 随机
    offset = distance * random.uniform(0.15, 0.35)

    # 两个中间控制点 (形成 S 形曲线)
    cp1 = (
        mid_x + nx * offset + random.uniform(-15, 15),
        mid_y + ny * offset + random.uniform(-15, 15),
    )
    cp2 = (
        mid_x - nx * offset * random.uniform(0.7, 1.0) + random.uniform(-10, 10),
        mid_y - ny * offset * random.uniform(0.7, 1.0) + random.uniform(-10, 10),
    )

    points.append(cp1)
    points.append(cp2)
    points.append((float(end[0]), float(end[1])))

    return points


def bezier_move(
    target_x: int,
    target_y: int,
    duration: float = 0.5,
    steps: int = 40,
    speed_factor: float = 1.0,
) -> bool:
    """
    使用贝塞尔曲线平滑移动鼠标到目标位置。

    Args:
        target_x: 目标 X 坐标
        target_y: 目标 Y 坐标
        duration: 移动总时长 (秒)
        steps: 采样步数 (越多越平滑)
        speed_factor: 速度系数 (1.0=正常)

    Returns:
        是否成功移动
    """
    if not HAS_PYNPUT:
        log.warning("pynput 未安装, 无法移动鼠标")
        return False

    try:
        mouse = MouseController()
        start_x, start_y = mouse.position
    except Exception as e:
        log.error(f"获取鼠标位置失败: {e}")
        return False

    # 调整持续时间和步数
    duration = duration / speed_factor
    steps = max(20, int(steps / speed_factor))

    # 生成控制点
    control_points = _generate_control_points(
        (start_x, start_y), (target_x, target_y)
    )

    # 沿贝塞尔曲线移动
    for i in range(steps + 1):
        t = i / steps
        # 使用 ease-in-out 调制 t (模拟人类加速/减速)
        t_eased = _ease_in_out(t)

        x, y = _bezier_point(t_eased, control_points)

        # 微小随机抖动 (模拟手抖)
        jitter_x = random.gauss(0, 1.5)
        jitter_y = random.gauss(0, 1.5)

        try:
            mouse.position = (int(x + jitter_x), int(y + jitter_y))
        except Exception:
            pass

        # 每步间隔
        step_delay = duration / steps
        time.sleep(step_delay * random.uniform(0.85, 1.15))

    # 微调到目标点
    try:
        mouse.position = (target_x, target_y)
    except Exception:
        pass

    log.debug(f"贝塞尔鼠标移动: ({start_x},{start_y}) → ({target_x},{target_y}), {duration:.2f}s")
    return True


def linear_move(
    target_x: int,
    target_y: int,
    duration: float = 0.15,
) -> bool:
    """
    直线移动鼠标 (简单场景, 如微小偏移)。
    非贝塞尔, 但仍带抖动。
    """
    if not HAS_PYNPUT:
        return False

    try:
        mouse = MouseController()
        start_x, start_y = mouse.position
    except Exception:
        return False

    steps = max(10, int(duration / 0.005))
    for i in range(steps + 1):
        t = i / steps
        t_eased = _ease_in_out(t)
        x = start_x + (target_x - start_x) * t_eased
        y = start_y + (target_y - start_y) * t_eased
        jitter_x = random.gauss(0, 1.0)
        jitter_y = random.gauss(0, 1.0)
        try:
            mouse.position = (int(x + jitter_x), int(y + jitter_y))
        except Exception:
            pass
        time.sleep(duration / steps * random.uniform(0.9, 1.1))

    try:
        mouse.position = (target_x, target_y)
    except Exception:
        pass

    return True


def _ease_in_out(t: float) -> float:
    """缓入缓出函数"""
    return t * t * (3 - 2 * t)


def click_at(x: int, y: int, button: str = "left") -> bool:
    """在指定位置单击"""
    if not HAS_PYNPUT:
        return False

    try:
        mouse = MouseController()
        # 先微移动到位置
        bezier_move(x, y, duration=random.uniform(0.15, 0.35))
        time.sleep(random.uniform(0.03, 0.08))
        # 点击
        from pynput.mouse import Button
        btn = Button.left if button == "left" else Button.right
        mouse.click(btn)
        time.sleep(random.uniform(0.02, 0.05))
        return True
    except Exception as e:
        log.error(f"点击失败: {e}")
        return False
