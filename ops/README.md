# OVH 采集与维护

## 运行范围

- `lock-ledger.service` 使用 systemd 动态低权限账号，仅监听 OVH 的 `127.0.0.1:18763`。不配置公网端口、反向代理或域名。回环仅限制网络入口，同机其他进程也可能读取公开行情。
- Windows 客户端运行时使用系统 OpenSSH 和已有的 `ovh` 别名。启用批处理模式和严格主机校验，无交互认证不可用时显示缓存。所有请求由 SSH 标准输入和输出转发，Windows 不开监听端口。仅查询目录、图标编号、公开外观编号与行情。不会上传交易、角色、区服、成本、备注、预警条件或未匹配的手填名称。
- 服务器按来源统一限速，公示、在售和魔盒目录独立更新。自动启动间隔至少一小时，只有魔盒失败时五分钟后重试。手动读取全量返回最近的完整缓存，空闲时唤醒更新任务。先核对自选和持仓，单件明细和近 30 个完整自然日的参考价按需获取。服务端同一商品的连续手动请求合并短时间内的结果。
- 道具图标按魔盒分类检查最新编号。数量增长时按游标读取新增记录，保留已有编号和图标。新增图标下载成功后才发布，失败仍保留上次快照。兼容旧客户端的完整目录请求，新版只接收内置目录之后的新增道具。
- 公示、在售和目录完整校验后才替换上次快照。初次全量完成前使用随代码发布的公开快照。客户端在没有 SSH 或外部站点不可用时保留本地有效版本。长期离线时应核对报价时间。

## 部署与校验

在已配置 SSH 的维护机，从项目根目录执行部署。只需 Python 标准库、OpenSSH 和远端 Debian 的 systemd、Python 3.11 及以上版本。部署账号需要对指定目录和 systemd 具有管理权限。不要把私钥放进项目。

```powershell
python -B ops/deploy.py
ssh ovh "systemctl is-active lock-ledger"
ssh ovh "sudo -n journalctl -u lock-ledger -n 20 --no-pager"
python -B -c "from relay import Relay; print(Relay().call('status'))"
```

部署脚本按白名单打包，校验 SHA-256，在 `/opt/lock-ledger/releases` 保留每次发布。链接 `/opt/lock-ledger/current` 指向运行版本。采集结果由 systemd 的 `StateDirectory=lock-ledger` 保存在 `/var/lib/lock-ledger`，与版本目录隔离。`status` 的 `boards` 是可供读取的快照完成时间及名称数，`status` 子项显示当前轮次进度。进度数字不能当成完整快照。

## 回退

出现问题可从部署输出的 `previous` 确认旧目录，检查对应的 `checksums` 后，将 `current` 原子切回旧目录。恢复该版本的 `ops/lock-ledger.service` 至同名 systemd 单元，执行 `systemctl daemon-reload` 与 `systemctl restart lock-ledger`，再核对服务状态与单件查询。若只需停止采集，使用 `systemctl disable --now lock-ledger`。保留状态目录，客户端会继续使用本地缓存。
