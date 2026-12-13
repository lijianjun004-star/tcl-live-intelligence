# 单间输入与逐班预览

只读。真实文件在受控目录里，由已获授权的使用者保管。公开仓库与 Codespaces 仅用于模拟复验。此处描述接口约定，不代表已获平台授权。不得用网页会话、临时登录凭据或未经批准的表格连接本程序。

## 直接试用

在一个尚未存在的临时目录输出。

```bash
python3 -B room_link.py --input examples/one-room.synthetic.json --out /tmp/one-room-demo
```

在本机运行 `python3 -B dashboard_server.py --file /tmp/one-room-demo/核算与证据.json` 可加载原有界面。逐班预览、字段清单、试填 XLSX 都是独立文件。示例第二班计划 120 分钟，延迟接班 5 分钟，实交 115 分钟。两场间停播 10 分钟，实际在播 105 分钟。同一场跨零点不会清空累计。缺少投放边界的班次，消耗单元格留空。无需安装依赖。

## 证据约定

- `mode` 只允许 synthetic、historical、authorized_observations。`write_allowed` 必须是 false，`as_of` 明确时区与本次截止。历史与实时需分批，禁止将演示改标签用于真实考核。
- `binding` 仅能指向一间事先核准的店、账号、房间和排班工作点，附 `valid_from`、`valid_until` 与独立的账号、房间、排班映射凭证编号。实际模式还校验指定店名摘要。模型或字符串相似度不能替人确认身份。凭证编号由资料保管人核准，程序不鉴定上游签名或凭证真伪。
- `binding.people` 把已核姓名或别名映射到本店唯一的 `person_key`，每条均要 `identity_ref`。真实映射只存于私有输入。重复别名、未经核实的人名、未知角色一律阻断。冒号、点号、短横线、下划线和字母数字可用于不含姓名的短编号。
- `binding.sheet` 固定用途、授权回执、工作簿标识 SHA-256、页签 ID、精确标题、有限 A1 范围与布局。`roster` 保存已授权副本的同一范围、二维值、修订号、`source=authorized_copy`、`read_ref`。私有输入请使用业务凭证代号，避免实名、账号与业务值进入日志。
- `rows` 支持带业务日、班号、工作点、人员、岗位、计划起止的七列表。`columns` 写经过复核的七个表头，顺序可变。明确业务日，凌晨班可沿用前一天业务日。
- `grid_07` 支持一个已确认房间自 A 列起的 28 行区块。首行工作点，其后为日期、星期、人员，再后为 07:00 至次日 07:00 的 24 个一小时格。从 1 日起每天两列，必须核到一列主播及一列助播或场控。`month` 格式 YYYY-MM，`month_ref` 证明年份。只在有 `paired_header_ref` 时识别第二列缺失的合并日期和星期。禁止填充空人员格。多人助播需要逐格 `shared_assistant_cells`，含绝对格号、顺序一致的人员键数组、确认凭证。不能把一间房曾经的别名或斜杠判定套到其他格子。
- `handoffs` 是独立的实交记录。按店、账号、房间、业务日、班号、角色和人精确匹配。起止均需秒级时刻与独立编号，可以在交接时共用同一时点证明。未闭合只留已证明状态。完全脱离窗口或超长记录需 `exception_ref`。未经确认的换人、新增班次进入人工核对，不能自动覆盖原人。可通过事先批准的修订版排班副本重跑。
- `sessions` 逐场独立，含同一范围标识、稳定场号、百应或罗盘的开播、下播证明。明确到秒才参与个人在播计算。只显示到分钟的历史明细用于房间核对，不补秒。`coverage` 独立证明开关播清单在特定时间内完整，只有落在证明区间内的班次能将缺口认定为停播。
- `channels` 每指标一个经核准的累计来源与 `measure_ref`。成交和新增粉丝允许已核准的平台明细、罗盘或大屏，消耗须有独立投放来源。单位为元或人。`observations` 的指标、来源、口径、单位与场号必须匹配，S/C/D 依次为统计截至、采集完成、实际展示。未知留空。手工值、时段增量、未核准边界、缺精确累计均不能替代交班读数。直播模式需要真实连续推进的时点，程序本身不启动采集或工作流。
- 已实交的主播在播时长等于实交区间与各已闭合场次的交集时长之和。对每个非空交集按同一场结尾累计减该段开头累计，缺一段不发总成绩。未经观察的开播基线也不补成零。助播只计计划与实交。输出以店、房、业务日、班号、岗位、人员建立行键，以行键和目标字段建立字段键，排除读数与来源版本。相同键重跑只做本地比对，没有远程去重回执。

## 已经批准的来源接入

1. **私有副本**　参考合成 JSON 结构，保留源头授权、版本与字段映射。在受控环境的仓库外运行。传入新输出目录，原结果不会被覆盖。
2. **独立导出**　可将 `handoffs`、`sessions`、`observations` 中的任意表替换为外部 CSV。删除对应内联表，增加 `exports` 下同名对象，内含 `read_approved=true`、`approval_ref`、本次 `sha256`、`columns`（标准字段→精确原表头）。复制件须最小化、每个文件仅含批准字段。参数 `--exports /approved/input` 指向目录，固定文件名为对应英文键加 .csv。UTF-8，可带 BOM，时间使用带时区的 ISO 8601，业务日期 YYYY-MM-DD。精度、来源、标识需来自登记或受控转换流程，不推测源字段。列名漂移、文件改变、同一张表给了两个来源都会阻断。结果包含来源摘要。它不代替对平台导出文件本身的授权审查。
3. **飞书只读 GET**　仅限已有文档读取授权和本人身份可见的范围。移除内联 `roster`，在受控环境通过现有凭据管理设施提供 `FS_ROSTER_BOOK` 和 `FS_ROSTER_USER_ACCESS_TOKEN`，再显式指定 `--feishu-read`。不在聊天、命令行参数、日志或仓库提供凭据。固定官方主机，先读单个页签标题，再精确 GET 一段值。禁止跳转、范围漂移、截断行列、合并格猜填、无授权自动降级。缺少审批时不运行联网读取。
4. **校验**　回看 `核算与证据.json` 中 `source_check`、`shift_times`、`draft`。`飞书逐班预览.csv` 含两种角色，`飞书待审.csv` 为主播分指标明细，`本地字段清单.json` 保存唯一键和空值。先审差异，禁止对正式表执行覆盖。核心核算工具的旧五表入口仅用于兼容性复核，正式来源核对应走 `room_link.py`。

## 官方说明

- [飞书电子表格读取单个范围](https://open.feishu.cn/document/server-docs/docs/sheets-v3/data-operation/reading-a-single-range)
- [Lark Sheets read single range](https://open.larksuite.com/document/server-docs/docs/sheets-v3/data-operation/reading-a-single-range)
- [GitHub Codespaces machine access](https://docs.github.com/en/rest/codespaces/machines)
- [GitHub Codespaces usage](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces)
