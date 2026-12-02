# CI/CD 自动化部署 · 实现流程讲解稿

> 用途：答辩 / 现场讲解「这套自动部署我是怎么实现出来的」。
> 讲法：**先讲清要解决什么问题 → 再讲我分哪几步搭起来 → 打开真实 yml 逐条讲一次 push → 最后讲健壮性和边界**。
> 真实环境：仓库 `ypy128317/travel-data`（分支 `main`）｜服务器 `101.37.234.52`｜部署目录 `/opt/travel-data`｜工作流 `.github/workflows/deploy.yml`
> 配套资料：`自动化部署完整流程.md`（技术细节）、`CI-CD手搓速记.md`（从零手敲命令）

---

## 一、时间分配表（按 5 分钟设计）

| 时间段 | 时长 | 讲什么 | 屏幕上指什么 | 必讲 |
|---|---|---|---|---|
| 0:00–0:30 | 30s | 一句话总述 + 三个角色 | 流程图 | ✅ |
| 0:30–1:15 | 45s | 为什么做 + 部署架构 | 架构图 | ✅ |
| 1:15–2:15 | 60s | 实现的四个阶段（怎么搭起来的） | 文件清单表 | ✅ |
| 2:15–3:30 | 75s | **核心**：一次 push，yml 的四步逐条拆 | `deploy.yml` | ✅ |
| 3:30–4:15 | 45s | 健壮性设计 + 真实踩过的坑 | yml 片段 | ✅ 亮点 |
| 4:15–4:45 | 30s | 现场演示动线 + 怎么验证 | Actions 页 | ✅ |
| 4:45–5:00 | 15s | 能力边界 + 收尾一句话 | — | ✅ |

> 时间被压缩到 **3 分钟**：砍掉「实现四阶段」和「踩坑」，只讲 ①②③⑤⑦；
> 时间放宽到 **8 分钟**：把「踩坑」展开成两个完整事故复盘，再加一段 `deploy.py` 本地一键部署的对比。

---

## 二、0:00–0:30｜开场：一句话 + 三个角色

**念这个：**

> 「我的项目做了一套 CI/CD 自动部署。效果就一句话：**我在本地敲一条 `git push`，服务器上就自动拉代码、同步前端、重建后端容器、验证上线，全程不用手动登录服务器。**」

**然后讲三个角色**（这是全场理解的钥匙，用类比讲）：

| 角色 | 代号 | 干什么 | 类比 |
|---|---|---|---|
| GitHub | 调度中心 | 收到 push，读 yml，派任务 | 老板下单 |
| `deploy.yml` | 任务说明书 | 写清「何时触发、在哪跑、做什么」 | 施工单 |
| 服务器上的 Runner | 干活的工人 | 真正执行 git / docker / curl | 工人 |

> **关键句（体现你懂分工）**：「GitHub 只负责派单，**它根本不碰我的服务器**；真正干活的是我自己装在服务器上的 Runner。」
> 补一句：「三者缺一不可——只有说明书没工人，活没人干；只有工人没说明书，不知道干啥。」

---

## 三、0:30–1:15｜为什么做 + 部署架构

**念这个：**

> 「手动部署要 SSH 上去、传文件、敲 docker 命令、再一个个接口试，容易漏、容易错、还不可复现。所以我把它固化成脚本，让**每次提交都是一次可重复的发布**。」

**架构（边画边讲，30 秒画完）**：

```
浏览器 ── HTTP :80 ──► 阿里云服务器 101.37.234.52
                         │
        ┌────────────────┼─────────────────┐
        ▼                ▼                 ▼
  travel-backend      travel-mysql      ./static（挂载卷）
  FastAPI :8000       MySQL 8 内网     前端页面
        │                │                 ▲
        └── Docker 内网 ──┘                 │ cp 覆盖即生效
             mysql_data 数据卷              │
                                            │
  另外：./kb_data 知识库挂载、.env 运行时密钥（都不进 Git）
```

**三个必须讲清的点**：

| 点 | 一句话 |
|---|---|
| 端口 | 公网 `80` 映射到容器 `8000`，用户访问不用带端口号 |
| 安全 | MySQL `3306` 只绑 `127.0.0.1`，公网连不上，Navicat 走 SSH 隧道连 |
| 数据不死 | MySQL 用 `mysql_data` 卷；`.env`、`kb_data`、`static` 都在宿主机，**重建容器不丢** |

> **关键句**：「容器是可以随时扔掉重建的，**数据必须放在容器外面**——这就是我用挂载卷和数据卷的原因。」

---

## 四、1:15–2:15｜实现的四个阶段（我怎么搭起来的）

> 这一段讲「实现顺序」，证明是**自己动手搭的**，不是背模板。按 ①→④ 讲。

| 阶段 | 我在哪操作 | 具体做了什么 | 产出 |
|---|---|---|---|
| ① 建仓库 + 拿 token | GitHub 网页 | 建空仓库；`Settings → Actions → Runners → New self-hosted runner` 拿注册 token | 一个 token（有时效） |
| ② 服务器装 Runner | SSH 到服务器 | 下载 Runner 包、解压、`config.sh` 注册、后台运行 | GitHub 上 Runner 变**绿色 idle** |
| ③ 本地写配置 | 本地 IDE | 写 Dockerfile、compose、`.github/workflows/deploy.yml` | 5 类配置文件 |
| ④ push 验证 | 本地终端 | `git push origin main` | Actions 变绿、网站更新 |

**阶段② 三条必背命令**（讲的时候指着说，不用全念）：

```bash
RUNNER_ALLOW_RUNASROOT=1 ./config.sh \
  --url https://github.com/ypy128317/travel-data --token <token> \
  --unattended --name exam-runner --labels self-hosted,aliyun
nohup ./run.sh > runner.log 2>&1 &
```

> **三个坑要主动说出来**（老师最爱问）：
> 「root 用户必须加 `RUNNER_ALLOW_RUNASROOT=1`；加 `--unattended` 否则会卡在交互提问；`--labels` 里的 `aliyun` 必须和 yml 的 `runs-on` **一字不差**，否则任务永远排队。」

**阶段③ 文件清单**（这张表是「实现」的证据）：

| 文件 | 作用 | 我项目里的真实名字 |
|---|---|---|
| 业务代码 | FastAPI 应用 | `app/main.py` |
| 镜像构建 | 装依赖、打包应用 | `Dockerfile.cn`（**注意不是 `Dockerfile`**） |
| 容器编排 | 端口、环境变量、挂载卷 | `docker-compose.cloud.yml` |
| 自动部署工作流 | 触发 + 四步 | `.github/workflows/deploy.yml` |
| 本地一键部署（补充手段） | SSH 传文件并验证 | `deploy.py` |

> **关键句**：「线上构建用的是 `docker-compose.cloud.yml` 里指定的 `Dockerfile.cn`，这个文件读 `requirements.txt` 装依赖。后面我会讲一个因为漏传它导致全站挂掉的真实事故。」

---

## 五、2:15–3:30｜核心：一次 push，yml 四步逐条拆

> **打开 `.github/workflows/deploy.yml` 对着念**，这段是全场最重要的 75 秒。

**先讲触发与调度**（15 秒）：

```yaml
on:
  push:
    branches: [main]
  workflow_dispatch:
concurrency:
  group: travel-data-production
  cancel-in-progress: false
runs-on: [self-hosted, aliyun]
```

> 「`push` 到 main 自动触发，`workflow_dispatch` 允许网页手动点。`concurrency` 保证**同一时间只有一个部署任务**，两次 push 撞车也不会同时改服务器目录。`runs-on` 就是匹配我前面注册的那个标签。」

**四步逐条拆**（表格直接照着讲）：

| 步骤 | 实际命令 | 为什么这么写（讲解重点） |
|---|---|---|
| **① 拉取最新代码** | 清 `GIT_CONFIG_*` 残留 → `git fetch` **重试 3 次** → `git reset --hard origin/main` → 检查 `.env` / `kb_data` / `static` | 清残留凭据避免认证失败；重试应对 GitHub 网络抖动；**绝不用 `git clean`**，会删掉运行时文件；关键文件丢了**立刻停止部署**，不带病上线 |
| **② 同步前端** | `cp -a app/static/. static/` | `static` 是 compose 挂进容器的卷，覆盖后**刷新浏览器就生效，不用重启后端** |
| **③ 重建后端** | `docker compose config -q` → `up -d --build backend` | 先校验配置语法；只重建 backend、**不碰 MySQL**；Docker 有缓存，代码没变不会真重启 |
| **④ 线上验证** | `sleep 8` → `docker ps` → curl 首页 / `app.js` / 地图页 / 城市接口 | **部署 ≠ 成功**，四个地址全 200 才算完成，这是最后一道门禁 |

> **12 字口诀（让听众记住）**：`拉代码 → 同步前端 → 重建后端 → 验证上线`
>
> **关键句**：「注意第①步我特意没用 `git clean`，第③步特意只 rebuild `backend` 而不是 `up -d --build` 全部——**这两处都是为了让数据库和运行时文件绝对安全**。」

---

## 六、3:30–4:15｜健壮性 + 真实踩坑（全场最加分）

**先讲四个设计**（一句话一个）：

| 设计 | 解决什么 |
|---|---|
| fetch 失败重试 3 次 | 国内服务器连 GitHub 会抖 |
| 关键文件存在性检查 | 配置丢了宁可不部署 |
| concurrency 单任务 | 防止并发部署互相覆盖 |
| 前端挂载卷 / 后端镜像分离 | 改前端秒级生效，改后端才重建 |

**再讲两个真实事故**（这段最有说服力，说明你真跑过）：

> 「**事故一：加支付宝沙箱时全站 000。** 我在本地装了 `cryptography`，但 `deploy.py` 的文件白名单里没有 `requirements.txt`，服务器镜像没装这个库，容器一直 Restarting。另外 compose 的 `environment:` 是**白名单**，不会自动读 `.env` 里所有变量，7 个 `ALIPAY_*` 必须显式写进去。后来我补了 `BUILD_FILES` 清单、把变量逐个注入，重建镜像才恢复。
> **结论**：**依赖清单和环境变量必须跟着代码一起进部署链路**，本地能跑不等于线上能跑。」

> 「**事故二：网站和 SSH 同时打不开。** 不是代码问题，是服务器系统进程卡死，公网全部 HTTP 000。处理办法是去云控制台**重启实例**，1–2 分钟恢复，数据一条没丢（因为都在数据卷里）。
> **结论**：**容器可以重建、机器可以重启，数据卷才是兜底。**」

> **关键句**：「这两次让我给部署链路加了两个习惯：**改了依赖就要检查构建清单**，**加了环境变量就要检查 compose 白名单**。」

---

## 七、4:15–4:45｜现场演示动线 + 验证

**如果现场让你操作，按这 4 步走**（一路讲一路点）：

| # | 动作 | 同时说什么 |
|---|---|---|
| 1 | 本地改一行 / 空提交 → `git push origin main` | 「现在我只做一件事：push」 |
| 2 | 打开仓库 **Actions** 页 | 「任务已经被派给服务器上的 Runner 了，注意不是 GitHub 云端在跑」 |
| 3 | 指着四个 step 名字念 | 「拉代码、同步前端、重建后端、验证上线」 |
| 4 | 等变绿，展开第 4 步读四个 `HTTP 200`，再刷新线上页面 | 「四个 200 全绿，页面已经更新——全程没有登录服务器」 |

**本项目 push 的真实写法**（本机有失效代理，直接 push 会 `Connection reset`）：

```bash
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY -u all_proxy -u ALL_PROXY \
  git push origin main
```

**部署后我还会验的**（口述即可，不用全敲）：

```bash
docker ps                                                  # 容器状态
docker compose -f docker-compose.cloud.yml logs -f backend  # 后端日志
curl -I http://101.37.234.52/ ; curl -I http://101.37.234.52/api/meta/cities
```

> 补充一句：「还有个 `deploy.py` 做本地兜底，`python deploy.py` 全量、`--frontend` 只传前端、`--verify` 只验证。但**正式发布以 GitHub Actions 为准**，因为它是拉整个仓库，不受本地文件白名单影响。」

---

## 八、4:45–5:00｜能力边界 + 收尾

**主动说不足**（比被问出来强）：

| 还差什么 | 一句话说明 |
|---|---|
| 测试门禁 | 目前没在部署前自动跑 pytest / 语法检查 |
| 自动数据库迁移 | 结构变更要手动在 Navicat 执行 SQL，否则会「代码上线了但表没有」 |
| 自动回滚 | 出问题靠 `git revert` 再 push 触发重部署 |
| HTTPS | 当前是 HTTP，正式上线要加域名 + 证书 + Nginx |

**收尾一句话（直接背）**：

> 「所以我这套 CI/CD 的价值是：**把发布从『人记步骤』变成『代码定义步骤』**，每次提交都可重复、可验证、可追溯。目前已覆盖代码→容器→公网验证的完整闭环，下一步补测试门禁和自动迁移，就能往生产级靠。」

---

## 九、追问防守（速查）

| 可能被问 | 怎么答 |
|---|---|
| 为什么用自托管 Runner？ | 托管 Runner 在境外，连国内服务器和内网 MySQL 慢且不稳；自托管直接在目标机跑，快、能访问内网，也不用把服务器凭证交给第三方 |
| `runs-on` 写错了会怎样？ | 任务一直 queued。config 的 `--labels` 与 yml 的 `runs-on` 必须完全一致，这里是 `self-hosted, aliyun` |
| 为什么不用 `git clean`？ | 会删 `.env`、`kb_data`、`static` 这些不在 Git 里的运行时文件。改成只 `reset --hard` 对齐代码，再单独做保护检查 |
| 改前端要重启后端吗？ | 不用。`static` 是挂载卷，覆盖后刷新即生效；只有后端代码变化才 `up -d --build backend` |
| 数据库会不会被部署删掉？ | 不会。`mysql_data` 是独立数据卷，工作流只重建 backend，不 `down -v`、不碰 mysql |
| 依赖 / 环境变量怎么保证同步？ | 这正是我踩过的坑：`requirements.txt` 和 compose 的 `environment:` 白名单都要跟着代码一起进部署链路 |
| push 成功但页面没更新？ | 先看 Actions 是不是红的；网络抖动导致拉代码失败就重推一次；再看浏览器缓存，Ctrl+F5 强刷 |
| yml 必须放哪？ | 仓库根目录 `.github/workflows/` 下，后缀 `.yml`，且分支是 `main` |
| roll back 怎么做？ | `git revert <SHA>` 再 push，让工作流重新部署回滚后的版本；不要只在服务器上 reset，否则下次又被拉回 main |

---

## 十、上台前一页纸

```
一句话：git push → 自动拉代码/同步前端/重建容器/验证上线，全程不登录服务器
三角色：GitHub 派单 · deploy.yml 说明书 · 服务器 Runner 干活
三要素：谁触发(on) · 在哪跑(runs-on) · 干什么(steps)
四阶段：建仓库拿token → 装Runner → 写配置 → push验证
四步口诀：拉代码 → 同步前端 → 重建后端 → 验证上线   ← 12 字
yml 四块：name / on / concurrency+runs-on / steps
label 一致：config 的 --labels = yml 的 runs-on = [self-hosted, aliyun]
三大坑：root 加 RUNNER_ALLOW_RUNASROOT · --unattended 免交互 · 云平台放行端口
两处安全设计：不用 git clean · 只 rebuild backend 不碰 mysql
两个真实事故：漏传 requirements.txt → 全站000；服务器进程卡死 → 云控制台重启
数据兜底：mysql_data 卷 + .env / kb_data / static 都在宿主机
边界：无测试门禁 · 无自动迁移 · 无自动回滚 · 还是 HTTP
```

---

*讲的时候：第 三、四 段可以照着念，第 五 段一定要打开 `deploy.yml` 指读，第 六 段的两个事故用自己的话讲效果最好。*
