# OVH 采集与维护

## 运行范围

- systemd 服务运行一个采集器，两个回环入口共享缓存和限速器。127.0.0.1:18763 仅供旧协议及维护查询。127.0.0.1:18764 使用 Waitress，仅由 [独立站点配置](lock-api.caddy) 反代。禁止代理桌面账本。
- HTTPS 只提供 GET /healthz 及 POST /api/v1/query。九种操作均限制字段与类型。请求上限 2048 字节。只信任本机反代传来的最后一个客户端地址。每来源初始 65 个额度，每秒恢复 2 个，每次请求消耗 1 到 4 个。超限返回 429，补采中且无缓存时返回 503。服务不记录请求正文。
- 各任务共用原有限速器。每小时分别采集公示、在售与增量目录。北京时间 00:10 起按外观补采近 30 个完整自然日的 W 类记录，保留上次成功时间和趋势。每天首轮完成后定期补齐新道具，失败项延后重试。重启继续使用已完成的单品文件。全站快照复用 10 秒。两个后台线程通过有界队列合并单品补采，手动刷新不会唤醒全站任务。
- 客户端使用固定 HTTPS 域名并校验证书。仅发送公开的外观编号、图标编号和必要参数。均价摘要随在售快照下发。交易、预警及其比较都留在本机。
- 道具图标按魔盒分类检查最新编号。数量增长时按游标读取新增记录，保留已有编号和图标。每轮最多深查一个到期分类，各分类间隔至少 24 小时。成功后保存分类进度，超时保留旧目录，续查时跳过已完成的深查。商品先发布，缺图独立重试。兼容旧客户端的完整目录请求，新版只接收内置目录之后的新增道具。
- 公示、在售和目录完整校验后才替换上次快照。初次全量完成前使用随代码发布的公开快照。客户端在离线或外部站点不可用时保留本地有效版本。长期离线时应核对报价时间。

## 万宝楼在售日报

- `market-days.sqlite` 位于服务状态目录。在售快照通过根、分区、分页和去重校验后，按规范名称合并。全表取采集启动时间，单品取成功观测时间。同秒优先单品，保留当日最后一条有效在售记录。下架不会改写为零，公示价与爱剑三 W 类记录不进入日报。每次启动和写入按北京时间保留今天和此前 89 天。窗口以外的日期不对外提供。
- `market` 响应附带 `dailyVersions`，键为北京时间自然日序号，值为该日规范化 JSON 的 SHA-256。原有用户继续读取旧字段。新客户端按本地缓存版本比对，通过 `{"op":"daily","days":[20813]}` 一批请求最多七个不同日期，仅接受窗口内的整数。日期等于 Unix 秒数加 28800 后整除 86400。响应按日期给出 `version` 和 `rows`，每个名称对应最低在售价（分）、在售件数和报价时间（Unix 秒）。缺失日期不返回。该操作不唤醒上游任务。
- 首次部署可通过 `--market-backup` 提供有原始时间戳的公开全市场 `market.json`，通过 `--wheel` 复用已校验的 Waitress 依赖。不要传入交易或个人数据。启动时重放可选旧快照、服务当前快照和有效单品记录。内置样本仅供首次采集前展示，禁止赋予新时间。仅导入有真实时间的历史，不推算其他日期。
- 客户端仅在本地 `market.sqlite` 的 `market_days` 表缓存服务器日报。首次优先请求昨天和七天前，后续只请求缺失或变化的日期。按天独立校验提交，错误保留之前的可用记录。使用旧版服务时客户端仍可查看实时行情。

## 1.3.8 更新核查

- 在售和公示各自保留最近两轮 *.rounds.json。查看 root、partitionTotal、raw、unique、names、gap 和 accepted。跨页差额容许值沿用 1% 或两条，低于上次一半的大范围缩量须另轮确认。任务进度不能替代发布结果。
- market 附带 singles、dailyVersions、references 和 coverage。独立只读 summary 用于在售请求失败或日报改版，旧客户端可继续读取原字段。focus 每批八个，按 history 返回 queued、running、deferred、failed、invalid、complete 或 empty。详情继续通过有界队列采集。
- 发布白名单包含 quotes.py。切换前应以 SQLite 备份接口和一致的 JSON 副本留档。优先在副本验证同款映射和日报变化，禁止改写观测时间。

## 部署与校验

在已配置 SSH 的维护机，从项目根目录执行部署。需要 Python、pip、OpenSSH 和远端 Debian 的 systemd、Python 3.11 及以上版本。部署账号需要对指定目录和 systemd 具有管理权限。不要把私钥放进项目。

```powershell
python -B ops/deploy.py
ssh ovh "systemctl is-active lock-ledger"
ssh ovh "sudo -n journalctl -u lock-ledger -n 20 --no-pager"
curl.exe -fsS https://lock-api.openurain.com/healthz
```

首次接入前检查 lock-api 的 A 记录与 Caddy 监听地址。备份原配置及状态目录，附加独立站点 import，先执行 `caddy validate --config /etc/caddy/Caddyfile`，通过后平滑重载。不要公开回环端口。内部状态通过维护连接在服务器本机向 18763 写入一行 `{"op":"status"}` 并换行。

部署脚本按白名单打包，校验 SHA-256，在 `/opt/lock-ledger/releases` 保留每次发布。链接 `/opt/lock-ledger/current` 指向运行版本。采集结果由 systemd 的 `StateDirectory=lock-ledger` 保存在 `/var/lib/lock-ledger`，与版本目录隔离。`status` 的 `boards` 是可供读取的快照完成时间及名称数，`status` 子项显示当前轮次进度。进度数字不能当成完整快照。

## 回退

若要撤回 API，先撤下本次独立站点的 import，保留其他站点与后续改动，验证并平滑重载 Caddy。可从部署输出的 `previous` 确认旧目录，检查对应的 `checksums` 后，将 `current` 原子切回旧目录。恢复该版本的 `ops/lock-ledger.service` 至同名 systemd 单元，执行 `systemctl daemon-reload` 与 `systemctl restart lock-ledger`，再核对服务状态与单件查询。若只需停止采集，使用 `systemctl disable --now lock-ledger`。保留状态目录，客户端会继续使用本地缓存。
