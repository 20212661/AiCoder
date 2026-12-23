# samples

W7 用的可信样例：两个**隔离**的副本，文件名相同、内容不同，所以两个任务的输出一旦混进对方，
内容立刻对不上。

| 目录 | 初始状态 | 修好之后 |
|---|---|---|
| `divider-a/` | `divide(a, b)` 不检查除数为 0 | 除数为 0 时抛出 `ValueError('b must not be zero')` |
| `divider-b/` | `remainder(a, b)` 不检查除数为 0 | 同上，余数用 `a % b` |

两边都有 `divider.py` 和 `wait.py`。`wait.py` 只做一件事：`python wait.py 秒数`——脚本模型用它
在两次写入之间停一会儿，好让一个任务在运行途中被取消，或者让订阅者断线重连。

`scripts/` 是脚本模型的脚本（[`aicoder exec --script`](../../docs/exec-protocol.md)），不需要密钥：

| 脚本 | 做什么 | 结局 |
|---|---|---|
| `divider-a.fix.json` | 写入修好的 `divider.py`，然后说完成 | `succeeded / checks_passed` |
| `divider-b.fix.json` | 同上，另一份内容 | `succeeded / checks_passed` |
| `divider-a.slow.json` | 写 `a.txt`，等 4 秒，写 `b.txt`，说完成 | `unverified`（跑过 Shell 命令，变更范围未知） |
| `divider-a.hold.json` | 同上，但等 20 秒 | 同上 |

服务登记的是这些目录的**副本**：Java 测试在临时目录里复制，证据脚本（`docs/stages/evidence/W7/samples.py`）
在仓库外复制。直接把这里登记进去也可以，只是任务会写进这些目录；演示之前恢复一下：

```powershell
git checkout -- aicoder-server/samples
git clean -fd aicoder-server/samples
```
