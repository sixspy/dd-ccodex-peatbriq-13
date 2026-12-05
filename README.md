# peatbriq · 泥炭压砖燃料台

**所属领域**：其它垂类  
**子方向**：泥炭·压砖结批与热值检定发运

贯通湿基采掘登记 → 晾晒含水采集 → 压砖机次结批 → 热值检定出证 → 垛码入库 → 发运扣垛吨。

## 技术栈

- FastAPI + SQLite（环境变量 `PEATBRIQ_DB`，默认 `data/peatbriq.db`）
- Vue 3 CDN（顶栏导航）+ 静态多页 + 原生 JS 表单，泥炭褐/苔藓绿英雄区
- Docker 单服务，宿主机端口 **13440**

## 演示账号

| 工号 | 口令 | 角色 |
| --- | --- | --- |
| `briquer` | `peat-demo` | 压砖工（可写） |
| `night` | `night-demo` | 夜班仓管（可写，f13 双工班竞格） |
| `viewer` | `peat-demo` | 只读巡察 |

## f13 · 仓管夜班：双请求抢倒同一仓格占用牌

主链路：**两请求同时抢同一仓格的「仓格占用牌」→ 唯一裁决落库 → 凭牌倒垛**。

- 裁决口径（甲）：`slot_tokens` 正式占用写入与 `mutex_holders` 占有锁（锁名
  `仓格占用牌:<slot_code>`）在同一 `BEGIN IMMEDIATE` 事务共提交；胜方打**一枚**正式戳，
  败方整笔回滚、正式占用零新增，仅由锁争用服务补一条 `lost` 争用痕。
- 数据库层部分唯一索引 `ux_slot_token_active ON slot_tokens(slot_id) WHERE status='正式'`
  兜底，**禁止双枚正式戳**；跨进程并发由 `busy_timeout` + 写锁裁决。
- 幻影分测：假双占（第二枚正式戳被索引拒绝）、假牌已发（伪造/跨格/已释放牌号不得倒垛）、
  假垛可倒（不存在的垛、无合格正式热值证链的满吨垛被策略闸拦截）。
- 页面页序：**占用页 `frontend/slot.html` → 垛场页 `frontend/stack.html` →
  倒垛页 `frontend/relocate.html` → 总览页 `index.html` → 登录页 `login.html`**；
  占用页内置「双请求同格双占」并发演练按钮，结果只按正式戳投影已占。
- 关键接口：`GET /api/slots`、`POST /api/slots`、`POST /api/slot-tokens`（裁决发牌）、
  `POST /api/slots/{ref}/claim|occupy`、`POST /api/slot-tokens/{code}/release`、
  `GET /api/slot-tokens`、`GET /api/occupancy`（看板）、`POST /api/relocations`（倒垛协同）、
  `GET /api/relocations`、`GET /api/mutex`（持锁行 + won/lost 痕迹）。
- 测试与竞速脚本：

```bash
pytest -q tests/pb_f13_slot_token.py tests/pb_f13_mirage_slot.py tests/pb_f13_race_slot.py
python scripts/race_pb_f13_slot.py                      # 直连 PEATBRIQ_DB 双线程竞速
python scripts/race_pb_f13_slot.py --db /tmp/r.db      # 指定库（每轮独立仓格，可重复）
python scripts/race_pb_f13_slot.py --base-url http://127.0.0.1:13440   # HTTP 全链路
```

脚本退出码 0 且输出 `RACE_VERDICT: PASS` 表示一胜一败、正式戳仅一枚、锁行唯一、痕迹齐全。

## 一键起（交付）

```bash
cd projects/30-peatbriq
docker compose up -d --build
```

浏览器打开 http://localhost:13440/login.html

## 本机开发 / 测试

```bash
cd projects/30-peatbriq
pip install -r requirements.txt
uvicorn app:app --reload --port 13440
pytest -q
python scripts/loc_count.py
```

## 业务不变量

1. 采掘塘未核清湿吨 → 禁止挂晾晒架次  
2. 晾晒架未收杆 → 禁止接入压砖机次  
3. 机次未结批 → 禁止出具**正式**热值证（影子证可试算）  
4. 无合格正式热值证 → 禁止垛入库与发运扣吨  
5. 外置氧弹热量计 / 含水快测仪默认为空桩，须联机或手工录入并留痕

## 后端模块（≥5）

`cut_flow` `dry_flow` `press_batch_flow` `calorific_flow` `stack_flow` `ship_flow`
`slot_flow`（f13 仓格占用服务 / 占用牌裁决）· `relocate_flow`（f13 倒垛协同服务）· `slot_token`（占用牌契约兼容层）
`calorimeter_stub` `moisture_stub` · `store` `identity` `mutex`（仓格占用牌锁争用）`policy`（策略闸）· `peat_rules` `domain_ref`

## 前端视图（≥3）

仓格占用页 `slot.html`、垛场页 `stack.html`、倒垛页 `relocate.html`、总览 `index.html`、
登录 `login.html`，以及湿基采掘、晾晒含水、机次结批、热值检定、发运扣垛、外置空桩（共 11 页）。
顶栏页序：占用页 → 垛场页 → 倒垛页 → 总览页 → 湿基采掘 → 晾晒含水 → 机次结批 → 热值检定 → 发运扣垛 → 外置空桩。