# XArknightsUID

<p align="center"><img src="XArknightsUID/ICON.png" width="200" height="200" alt="XArknightsUID"></p>

<h3 align="center">明日方舟全能查询插件 · GsCore</h3>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="">
  <img src="https://img.shields.io/badge/license-GPL--3.0--or--later-green" alt="">
  <img src="https://img.shields.io/badge/gsuid__core-plugin-8a2be2" alt="">
</p>

## 简介

XArknightsUID 是运行在 [GsCore](https://github.com/Genshin-bots/gsuid_core) 上的明日方舟插件，
覆盖账号绑定、干员查询、基建计算、卫戍协议战绩、签到检票与公告推送。

所有卡片采用 HTML 模板 + Playwright 渲染，自带深色玻璃质感界面，支持高清长图输出。

## 功能

| 分类 | 能力 |
| --- | --- |
| 账号 | 手机号 / 扫码登录、UID 绑定与切换、日服账号管理 |
| 查询 | 综合信息卡、体力、干员图鉴、档案、立绘（原图） |
| 计算 | 搓玉（合成玉）耗时、挖矿（龙门币）产出，支持时间反推 |
| 战绩 | 卫戍协议：奖杯、规程等级、常用策略/盟约、对局记录、称号总览 |
| 签到 | 森空岛每日签到、自动签到、结果订阅 |
| 检票 | 森空岛登岛检票、自动检票、结果订阅 |
| 推送 | 鹰角官方公告渲染、B 站官方动态（含扫码登录） |
| 娱乐 | 日服抽卡记录、十连模拟 |

## 安装

### 命令安装

```
core安装插件 XArknightsUID
```

### 手动安装

```bash
cd gsuid_core/plugins
git clone https://github.com/BYGLY/XArknightsUID.git --depth=1 --single-branch
```

### 依赖

```bash
pip install -r requirements.txt
playwright install chromium
```

> 首次安装必须执行 `playwright install chromium`，否则所有图片类功能无法渲染。

## 命令

| 命令 | 说明 |
| --- | --- |
| `ark帮助` | 命令总览（帮助图） |
| `ark登录` / `ark扫码登录` | 森空岛账号登录 |
| `ark查看` / `ark切换uid` | 查看绑定、切换当前 UID |
| `ark绑定uid` / `ark删除uid` | 绑定或解绑 UID |
| `ark卡片` | 综合信息卡 |
| `ark每日` / `ark查询体力` | 每日状态、体力 |
| `ark图鉴 <干员>` / `ark档案 <干员>` | 图鉴截图、干员档案 |
| `ark立绘 <干员>` | 立绘原图 |
| `ark搓玉 <数量> [贸易 制造]` | 合成玉耗时计算 |
| `ark挖矿 <数量> [贸易 制造]` | 龙门币产出计算 |
| `ark卫戍` | 卫戍协议战绩卡 |
| `ark签到` / `ark全部签到` | 手动签到 / 批量签到 |
| `ark开启自动签到` / `ark关闭自动签到` | 自动签到开关 |
| `ark检票` / `ark全部检票` | 登岛检票 |
| `ark公告 <cid>` | 官方公告渲染 |
| `ark订阅公告` / `ark取消订阅` | 公告推送订阅 |
| `ark动态` | 手动拉取 B 站最新动态 |
| `ark日服抽卡` / `ark十连` | 抽卡记录、模拟十连 |

完整列表见 `ark帮助`。

## 配置

配置项位于 `data/XArknightsUID/config.json`，可在网页控制台修改：

- `XArknightsUID_AnnMinuteCheck`：公告检查间隔（分钟）
- `XArknightsUID_PlaywrightPath`：自定义 Chromium 路径（可选）
- `XArknightsUID_KeepBrowser`：渲染后是否常驻浏览器（默认开启，加速连续出图）

## 常见问题

**图片渲染失败**：确认已执行 `playwright install chromium`，或安装系统 Chromium 后设置 `XArknightsUID_PlaywrightPath`。

**登录后提示未授权**：森空岛凭证会过期，重新 `ark扫码登录` 即可。

**B 站动态拉取为空**：匿名请求可能被风控，管理员执行 `arkB站登录` 扫码后即可稳定拉取。

## 许可

本项目基于 GPL-3.0-or-later 协议开源。
