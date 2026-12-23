# order-service-acceptance

对 [../order-service](../order-service) 的外部验收：一份只读判定器、参考解，以及脚本模型要写的内容。

它和样例是两个目录。演示时 AiCoder 以 `examples/order-service` 为工作区，Agent 的写权限止于该目录，够不到这里——判定器和参考解不会被被测的一方改写。

## 目录

| 路径 | 内容 |
|---|---|
| [judge.py](judge.py) | 只读判定器。编译样例的 `src/main/java` 并运行外部用例，按需求输出通过/失败 |
| [pom.xml](pom.xml)、`src/test/java/…/OrderQueryAcceptanceTest.java` | 判定工程：自己的 pom 和 5 条外部用例 |
| [reference/](reference) | 参考解：`OrderPage`、`OrderService`、`OrderController` 和它自带的测试 |
| [scripted/OrderService.round1.java](scripted/OrderService.round1.java) | 脚本模型的首版补丁：实现了按状态分页，但 `subList` 没有截到末尾，最后一页和越过末尾的页会抛异常 |
| [scripted/LegacyExportTest.java](scripted/LegacyExportTest.java) | W3-5 用的“无关失败”：一个运行前就失败、和任务无关的用例 |
| [scenario.py](scenario.py) | 上面的内容以数据形式提供，供测试和证据脚本使用 |
| `mvnw`、`mvnw.cmd`、`.mvn/` | 判定工程自己的 Maven Wrapper（3.9.16），与样例的无关 |

## 运行判定器

在仓库根目录（需要 JDK 17+；第一次运行会下载 Maven 发行版和依赖）：

| 平台 | 命令 |
|---|---|
| Windows | `.venv\Scripts\python.exe examples\order-service-acceptance\judge.py --sample examples\order-service` |
| Linux / macOS | `.venv/bin/python examples/order-service-acceptance/judge.py --sample examples/order-service` |

选项：`--json <文件>` 另存结构化结果，`--log <文件>` 保留完整 Maven 输出，`--offline` 传 `-o`，`--build-dir <目录>` 指定构建目录（默认是临时目录）。

退出码：`0` 全部需求通过；`1` 至少一条失败；`2` 构建本身失败或参数有误。

```
requirement                  result   test
old_api_compatible           passed   …AcceptanceTest.oldApiStillReturnsTheFullArray
status_filter                failed   …AcceptanceTest.statusFilterKeepsOnlyMatchingOrdersInOrder  —  …
page_boundary                failed   …
cross_page_no_dup_no_loss    failed   …
empty_result                 failed   …
```

## 判定器怎么做到只读

- 判定工程用自己的 `pom.xml`，`sourceDirectory` 指向样例的 `src/main/java`（通过环境变量 `ORDER_SAMPLE_DIR` 传入）。样例自己的 `pom.xml`、`target/` 和测试都不参与判定。
- 构建目录是临时的（`ORDER_JUDGE_BUILD_DIR`），样例目录里不会出现任何新文件。
- 外部用例只经过 HTTP 接口（独立的 MockMvc，构造器注入固定数据），不依赖实现的方法名，所以原始版本、参考解和模型的补丁用同一份代码判定。

## 五条需求

| 编号 | 用例 | 检查什么 |
|---|---|---|
| `status_filter` | `statusFilterKeepsOnlyMatchingOrdersInOrder` | `?status=PAID&page=0&size=2` 只含 PAID、保持顺序，`total` 是该状态的总数 |
| `page_boundary` | `lastPageIsPartialAndPagesBeyondTheEndAreEmpty` | 最后一页可以不满；越过末尾的页码返回空 `items`，不报错 |
| `cross_page_no_dup_no_loss` | `pagesInSequenceNeitherRepeatNorSkip` | 按顺序翻完每一页，恰好得到该状态的全部订单；除最后一页外每页都满 |
| `empty_result` | `statusWithNoOrdersGivesAnEmptyPage` | 没有订单的状态返回空 `items` 和 `total: 0` |
| `old_api_compatible` | `oldApiStillReturnsTheFullArray` | 不带参数的 `GET /api/orders` 仍是全部订单的数组 |

原始样例只通过最后一条；参考解五条全过。详见 [W3 验收记录](../../docs/stages/W3.md)。
