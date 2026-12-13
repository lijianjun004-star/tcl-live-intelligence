# 飞书登记演练

**当前只在内存里模拟。飞书写回未验证。** 这个模块不含 HTTP 客户端，不接收真实凭证，不能连正式表，也不安装定时任务。

## 先看样例

原核算样例有 3 班主播、1 班助播。第一次核对 20 个适用格，填入并回读 18 格，另 2 格消耗缺凭证，保持空白。第二次复跑相同数据新增 0 格。已确定的消耗 0 仍保留。助播记录两种工时，不记录主播销售或在播时长。

将接入模块所在目录和 P03.1 程序目录加入 Python 模块路径后，在接入模块目录运行。

```bash
python3 -B -m unittest -v test_feishu_target
```

示例代码如下。

```python
import json
from pathlib import Path
import room_link
from feishu_target import demo_target, MemorySheet, sync

sample = Path(room_link.__file__).parent / "examples" / "one-room.synthetic.json"
report, rows = room_link.build(json.loads(sample.read_text(encoding="utf-8")))
target = demo_target(rows)
sheet = MemorySheet(target)
first = sync(rows, target, sheet)
repeat = sync(rows, target, sheet)
assert sheet.write_count == 18
assert sum(x["written"] for x in repeat) == 0
```

## 字段规则

| 列 | 核对条件 |
| --- | --- |
| A–G | 预留登记键、店铺键、房间键、业务日、班次键、岗位、人员键。固定行发生移动或身份不符时停止 |
| H–J | 计划秒、实交秒、在播秒。计划和实交须与起止时间一致，助播不填在播秒 |
| K–M | 本班成交元、增粉、消耗元。缺值不发写请求，净额以经核准的实际交接和场次为准 |
| N | 保留公式，禁止写入 |

以上是独立演示副本的布局，不能直接套用到现有经营表。只有带 DEMO 标识且 write_allowed 为 false 的 P03.1 合成记录可以进入模拟。预留表在首次演练时创建一次，重跑必须复用同一个 MemorySheet。记录顺序改变不改变行键。单一输入只允许一家店的一个房间。

## 回执含义

| 状态 | 应如何理解 |
| --- | --- |
| VERIFIED | 已填字段在内存模拟中逐格回读相符。另查 missing 确认是否仍有缺项 |
| UNCHANGED | 对照已有回执无变化，模拟写入 0 格 |
| BLOCKED | 来源、身份、表头、角色或值异常，或前一行已经停止处理 |
| CONFLICT | 预留行不符、人工修改、已有未知值、公式或与上一次结果冲突。保持原状，人工复核 |
| RETRY | 模拟写入前后超时。重跑先读后比对，只补未完成项 |
| READBACK_FAILED | 模拟返回的范围、数量或内容不符，停止后续处理，不覆盖现值 |

所有回执固定 simulated=true、remote_writes=0。written 是模拟修改的单元格数量，超时后也可能大于 0。适配器不把部分成功自动当作整班已确认。每次先核整行，再对适用空格逐个模拟 PUT，逐个模拟 GET，末尾再核整行。仅同一进程的内存锁和模拟归属记录支持并发与重跑。重启会丢失状态，不能据此声称具备线上并发、跨进程恢复或回滚保证。

## 真实试写前

必须另行核准单独的飞书测试文件和页签、与源表不同的文件标识、固定表头、各房间预留键范围、可写列、公式区以及读写权限。真实程序还须具备跨进程锁、持久回执、异常人工复核、备份与恢复验证。发生人工改动时禁止盲目覆盖。若无法确认单元格归属或排除并发修改，保持待填预览。需在独立副本逐格试写回读、重跑查重后再验收。此处未执行这些真实操作。

官方协议参考 [读取单个范围](https://open.larksuite.com/document/server-docs/docs/sheets-v3/data-operation/reading-a-single-range?lang=en_us) 与 [写入单个范围](https://open.larksuite.com/document/server-docs/docs/sheets-v3/data-operation/write-data-to-a-single-range?lang=en_us)。读取时使用 valueRenderOption=Formula 核查公式正文。写范围内已有内容会被覆盖，因此只允许预检通过的单格请求。文档只证明接口格式，无法证明本店实际权限。
