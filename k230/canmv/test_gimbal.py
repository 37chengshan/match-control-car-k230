"""K230 云台驱动板测试脚本 - 基于步进电机控制逻辑。"""

from machine import Pin
import time

# ─── 云台驱动板接线定义 ───
# 云台驱动板左侧接口 → K230 物理针脚 → K230 功能
PIN_RST = 2      # Pin 7  → GPIO2  (复位，低有效，需拉高)
PIN_SLP = 3      # Pin 8  → GPIO3  (睡眠，低有效，需拉高)
PIN_DCY = 4      # Pin 10 → GPIO4  (衰减模式)
PIN_DIR = 5      # Pin 11 → GPIO5  (方向控制)
PIN_PWM = 47     # Pin 12 → GPIO47 / PWM3 (PWM 速度控制)

# 步进电机参数
STEP_ANGLE = 0.05625  # 每步 0.05625 度


def test_gimbal():
    """测试云台驱动板基本功能。"""
    print("=" * 60)
    print("K230 云台驱动板测试程序")
    print("=" * 60)
    print(f"\n接线配置：")
    print(f"  RST  → GPIO{PIN_RST} (Pin 7)")
    print(f"  SLP  → GPIO{PIN_SLP} (Pin 8)")
    print(f"  DCY  → GPIO{PIN_DCY} (Pin 10)")
    print(f"  DIR  → GPIO{PIN_DIR} (Pin 11)")
    print(f"  PWM  → GPIO{PIN_PWM} (Pin 12)")
    print(f"  步进角: {STEP_ANGLE} 度/脉冲")
    print("-" * 60)

    # 初始化 GPIO 引脚
    print("\n[1/6] 初始化 GPIO 引脚...")
    rst = Pin(PIN_RST, Pin.OUT)
    slp = Pin(PIN_SLP, Pin.OUT)
    dcy = Pin(PIN_DCY, Pin.OUT)
    dir_pin = Pin(PIN_DIR, Pin.OUT)
    pwm_pin = Pin(PIN_PWM, Pin.OUT)
    print("  ✓ GPIO 初始化完成")

    # 使能驱动板：RST=高, SLP=高 (低有效)
    print("\n[2/6] 使能驱动板...")
    rst.value(1)    # 复位释放
    slp.value(1)    # 唤醒驱动板
    dcy.value(1)    # 快速衰减模式
    dir_pin.value(1)  # 正向
    time.sleep_ms(100)
    print(f"  RST={rst.value()}, SLP={slp.value()}, DCY={dcy.value()}")
    print("  ✓ 驱动板已使能")

    # 测试方向控制
    print("\n[3/6] 测试方向控制...")
    print("  → 正向 (DIR=1)")
    dir_pin.value(1)
    time.sleep_ms(500)

    print("  → 反向 (DIR=0)")
    dir_pin.value(0)
    time.sleep_ms(500)
    print("  ✓ 方向控制正常")

    # 测试 1: 慢速正向旋转 2 秒 (约 10Hz = 0.5625 度/秒)
    print("\n[4/6] 测试 1: 慢速正向旋转 2 秒 (约 10Hz)...")
    dir_pin.value(1)
    dcy.value(1)

    # 计算脉冲数: 10Hz × 2秒 = 20 个脉冲
    pulse_count = 20
    pulse_period_us = 100000  # 10Hz = 100ms = 100000us

    print(f"  预计脉冲: {pulse_count} 个, 预计转动: {pulse_count * STEP_ANGLE:.2f} 度")
    for i in range(pulse_count):
        pwm_pin.value(1)
        time.sleep_us(1000)  # 1ms 脉冲宽度
        pwm_pin.value(0)
        time.sleep_us(pulse_period_us - 1000)  # 剩余时间

    print("  ✓ 慢速正向测试完成")

    # 测试 2: 慢速反向旋转 2 秒
    print("\n[5/6] 测试 2: 慢速反向旋转 2 秒 (约 10Hz)...")
    dir_pin.value(0)
    pulse_count = 20

    print(f"  预计脉冲: {pulse_count} 个, 预计转动: {pulse_count * STEP_ANGLE:.2f} 度")
    for i in range(pulse_count):
        pwm_pin.value(1)
        time.sleep_us(1000)
        pwm_pin.value(0)
        time.sleep_us(pulse_period_us - 1000)

    print("  ✓ 慢速反向测试完成")

    # 测试 3: 角度定位 - 转动 45 度
    print("\n[6/6] 测试 3: 角度定位 - 转动 45 度...")
    dir_pin.value(1)

    # 计算 45 度需要的脉冲数: 45 / 0.05625 = 800
    target_angle = 45
    pulse_count = int(target_angle / STEP_ANGLE)

    print(f"  目标角度: {target_angle} 度, 需要脉冲: {pulse_count} 个")

    # 快速旋转 (100Hz)
    pulse_period_us = 10000  # 100Hz = 10ms
    for i in range(pulse_count):
        pwm_pin.value(1)
        time.sleep_us(500)  # 0.5ms 脉冲宽度
        pwm_pin.value(0)
        time.sleep_us(pulse_period_us - 500)

    print(f"  ✓ 转动 {target_angle} 度完成 (共 {pulse_count} 个脉冲)")

    # 复位驱动板
    print("\n" + "=" * 60)
    print("测试完成！正在关闭驱动板...")
    rst.value(0)
    slp.value(0)
    pwm_pin.value(0)
    print("  ✓ 驱动板已关闭")
    print("=" * 60)


def rotate_angle(angle, speed_hz=100, direction=1):
    """
    精确旋转指定角度。

    Args:
        angle: 目标角度（度）
        speed_hz: 旋转速度（Hz）
        direction: 方向，1=正向，0=反向
    """
    print(f"\n旋转 {angle} 度 (方向={'正向' if direction == 1 else '反向'}, 速度={speed_hz}Hz)...")

    # 初始化
    rst = Pin(PIN_RST, Pin.OUT)
    slp = Pin(PIN_SLP, Pin.OUT)
    dcy = Pin(PIN_DCY, Pin.OUT)
    dir_pin = Pin(PIN_DIR, Pin.OUT)
    pwm_pin = Pin(PIN_PWM, Pin.OUT)

    # 使能驱动板
    rst.value(1)
    slp.value(1)
    dcy.value(1)
    dir_pin.value(direction)
    time.sleep_ms(50)

    # 计算脉冲数
    pulse_count = int(angle / STEP_ANGLE)
    pulse_period_us = 1000000 // speed_hz  # 周期（微秒）

    print(f"  脉冲数: {pulse_count}, 周期: {pulse_period_us}us")

    # 发送脉冲
    for i in range(pulse_count):
        pwm_pin.value(1)
        time.sleep_us(500)  # 脉冲宽度 0.5ms
        pwm_pin.value(0)
        time.sleep_us(pulse_period_us - 500)

    # 关闭驱动板
    rst.value(0)
    slp.value(0)
    print(f"  ✓ 旋转完成，共 {pulse_count} 个脉冲")


if __name__ == "__main__":
    print("K230 云台控制测试")
    print("=" * 60)
    print("\n使用方法：")
    print("  test_gimbal()          - 运行完整测试")
    print("  rotate_angle(45)       - 旋转 45 度")
    print("  rotate_angle(90, 50)   - 旋转 90 度，速度 50Hz")
    print("\n示例：")
    print("  >>> test_gimbal()")
    print("  >>> rotate_angle(45)")
    print("=" * 60)
