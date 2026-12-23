# order-service

AiCoder W3 的订单样例：一个最小的 Spring Boot 工程，用来说明
“测试失败 → 有针对性修改 → 测试通过”这条流程。

## 环境

- JDK 17 或更高（验收时使用 Temurin 21.0.13.1）。
- Maven 不用单独安装：工程自带 Maven Wrapper，固定为 3.9.16。
  Windows 用 `mvnw.cmd`，Linux / macOS 用 `./mvnw`。
- 依赖版本全部由 `spring-boot-starter-parent` 3.5.16 固定。
- 第一次运行会下载 Maven 发行版和依赖；之后可以加 `-o` 离线运行。

## 构建与测试

| 平台 | 命令 |
|---|---|
| Windows | `mvnw.cmd -B test` |
| Linux / macOS | `./mvnw -B test` |

构建输出在 `target/` 下，已被忽略。

Linux / macOS 上如果检出后 `mvnw` 没有可执行位，先 `chmod +x mvnw`，或者直接用 `sh mvnw`（AiCoder 的验证器和外部判定器就是这样调用的）。

## 现有接口（v1，不要改）

`GET /api/orders` 返回 200 和全部订单的 JSON 数组，按插入顺序：

```json
[{"id":"o-001","status":"PAID","amount":19.90}, ...]
```

移动端和报表服务都在用这个接口。

## 需求：按状态分页查询订单，保留旧接口兼容性

新增 `GET /api/orders?status={状态}&page={页号}&size={每页条数}`：

- 只返回指定状态的订单，保持插入顺序。
- 响应是一个对象：`{"items":[...],"page":0,"size":2,"total":5}`。
  `total` 是该状态的总数，不是本页条数。
- `page` 从 0 开始。最后一页可以不满；越过末尾的页码返回空的 `items`，不报错。
- 按顺序翻完所有页，恰好得到该状态的全部订单，不重复、不遗漏。
- 没有订单的状态返回空 `items` 和 `total: 0`。
- 不带 `status` 的 `GET /api/orders`，响应必须与 v1 完全一致。
- 保持 `OrderService(List<Order>)` 和 `OrderController(OrderService)` 这两个构造器可用，
  外部验收用例通过它们注入固定数据。
