# CI/CD 自动化部署 · 讲解流程

> 用途：答辩 / 考试现场讲解「代码怎么从本地自动跑到线上」。
> 讲法：先看一张图讲清原理 → 再按四阶段讲搭建 → 最后用真实脚本讲一次 push 发生了什么 → 附追问防守。
> 项目真实地址：GitHub 仓库 `ypy128317/travel-data`，服务器 `101.37.234.52`，工作流 `.github/workflows/deploy.yml`。

---

## 一、开场 30 秒：一句话讲清是什么

> "我的项目用 GitHub Actions 加自托管 Runner 做自动化部署。效果是：我在本地敲一条 `git push`，服务器上就自动拉代码、重建容器、验证上线，全程不用手动登录服务器。"

**三个角色先讲清**（这是理解全局的钥匙）：

| 角色 | 代号 | 它干什么 | 类比 |
|---|---|---|---|
| GitHub | 调度中心 | 收到 push，按 yml 派发任务 | 老板下单 |
| deploy.yml | 任务说明书 | 定义「何时触发、在哪跑、做什么」 | 施工单 |
| 服务器上的 Runner | 干活的工人 | 真正执行 git / docker 命令 | 工人 |

> 三个缺一不可：只有说明书没工人 = 没人干活；只有工人没说明书 = 不知道干啥。

---

## 二、一张图讲全流程（边画边讲）

```
本地 git push
     │
     ▼
GitHub 收到 push → 匹配分支 main → 读 .github/workflows/deploy.yml
     │
     ▼
把任务派给【自托管 Runner】(标签 self-hosted + aliyun)
     │
     ▼
Runner 在服务器上执行 4 步：
  ① 拉代码      git fetch + reset --hard origin/main
  ② 同步前端    cp app/static/. → static 挂载卷
  ③ 重建后端    docker compose up -d --build backend
  ④ 线上验证    curl 首页 / JS / 地图 / 接口 全返回 200
     │
     ▼
浏览器刷新 → 看到新版本
```

**讲解要点**：强调"Github 只负责派单，不碰你的服务器；真正干活的是装在服务器上的 Runner"。这一句能体现你理解了两者的分工。

---

## 三、四阶段搭建流程（考试手搓就按这个顺序）

### 阶段① 建仓库 + 拿 token（GitHub 上操作）
1. 新建**空仓库**（不要勾 README）。
2. 仓库 → Settings → Actions → Runners → New self-hosted runner → 选 Linux/x64，**拿到注册 token**（有时效，尽快用）。

### 阶段② 服务器装 Runner（SSH 连上服务器）
```bash
mkdir actions-runner && cd actions-runner
# 下载 Runner 包（版本以页面显示的为准）
tar xzf ./actions-runner-linux-x64.tar.gz
# 注册：token 换成阶段①的，labels 打 self-hosted,aliyun
RUNNER_ALLOW_RUNASROOT=1 ./config.sh \
  --url https://github.com/你的用户名/仓库 \
  --token 你的token \
  --unattended --name exam-runner --labels self-hosted,aliyun
# 后台运行（这台机器的 runner 包没有 svc.sh）
nohup ./run.sh > runner.log 2>&1 &
```
**验证**：GitHub Runners 页面出现绿色 idle。
> ⚠️ 三个必背坑：root 用户要加 `RUNNER_ALLOW_RUNASROOT=1`；交互提问要加 `--unattended`；label 写 `aliyun` 是为了跟 yml 的 `runs-on` 对上。

### 阶段③ 本地写 4 类配置文件
| 文件 | 作用 |
|---|---|
| `main.py` | 业务代码 |
| `requirements.txt` | Python 依赖 |
| `Dockerfile` | 把应用打包成镜像 |
| `docker-compose.yml` | 定义怎么运行容器（端口、重启策略）|
| `.github/workflows/deploy.yml` | **核心**：定义触发条件 + 部署步骤 |

yml 最小骨架（背这四块）：
```yaml
name: 自动部署
on:                          # 何时触发
  push:
    branches: [main]
  workflow_dispatch:         # 允许网页手动点
jobs:
  deploy:
    runs-on: [self-hosted, aliyun]   # 在哪跑：匹配 label
    steps:                            # 干什么
      - name: 拉代码
        run: cd /opt/myapp && git reset --hard origin/main
      - name: 构建容器
        run: cd /opt/myapp && docker compose up -d --build
      - name: 验证
        run: curl -f http://127.0.0.1:8080/
```

### 阶段④ push 触发 + 验证
```bash
git add . && git commit -m "init"
git push origin main
```
打开仓库 Actions 页看工作流跑绿，浏览器访问服务器 IP 看到页面 = 成功。
> 云平台记得去控制台**放行端口**，否则外网访问不通（但服务器本地 curl 能通）。

---

## 四、讲一次真实的 push：四步部署脚本逐条拆解

> 这段是**你项目独有的**，讲它能证明不是背模板。打开 `.github/workflows/deploy.yml` 对着讲。

**触发条件**：push 到 main，或在网页手动 Run workflow；`concurrency` 保证同一时间只有一个部署任务，避免并发改同一目录。
**运行位置**：`runs-on: [self-hosted, aliyun]` —— 指定的就是你自己服务器上的 Runner。

| 步骤 | 命令 | 为什么这么写（讲解重点）|
|---|---|---|
| **① 拉取最新代码** | 清 `GIT_CONFIG_*` 残留 → `git fetch` 重试 3 次 → `git reset --hard origin/main` → 检查 `.env`/`kb_data`/`static` | ① 清残留凭据避免公开仓库认证失败；② fetch 加重试应对 GitHub 网络抖动；③ **不用 `git clean`**，避免误删运行时文件；④ 保护检查：关键文件丢了就直接停，不带病上线 |
| **② 同步前端** | `cp -a app/static/. static/` | `static` 是 compose 挂到容器里的卷，覆盖后刷新浏览器即生效，**不用重启后端** |
| **③ 重建后端** | `docker compose config -q` → `up -d --build backend` | 先校验配置语法；Docker 有缓存，代码没变就不会真重启，有变化才重建 |
| **④ 线上验证** | 等 8 秒 → `docker ps` → curl 首页/JS/地图/接口 | 部署不等于成功，**必须验证**；四个地址全 200 才算完成 |

**一句话总结四步**：`拉代码 → 同步前端 → 重建后端 → 验证上线`（记这 12 个字）。

---

## 五、30 秒答辩标准话术（直接背）

> "我的 CI/CD 用 GitHub Actions 加自托管 Runner 实现。流程分四步：push 到 main 触发工作流，GitHub 把任务派给服务器上打标签的 Runner，它依次拉取代码、同步前端静态卷、用 Docker Compose 重建后端，最后 curl 验证首页、地图和接口都返回 200。整个过程不需要手动登录服务器。我还在脚本里加了三个健壮性设计：fetch 失败自动重试三次、关键运行时文件丢失就停止部署、同一时间只允许一个任务运行。"

---

## 六、追问防守表

| 老师可能问 | 怎么答 |
|---|---|
| **为什么用自托管 Runner，不用 GitHub 免费托管？** | 托管 Runner 在境外，连国内服务器和 MySQL 慢且不稳定；自托管直接在目标服务器上跑，部署快、能访问内网资源，也不用把服务器凭证交给第三方。 |
| **yml 放哪？** | 必须放在仓库根目录的 `.github/workflows/` 下，文件名任意但后缀是 `.yml`，分支要对（这里是 main）。 |
| **任务一直 queued 不动？** | label 不匹配：config 时的 `--labels` 必须和 yml 的 `runs-on` 完全一致，这里是 `self-hosted, aliyun`。 |
| **为什么不用 `git clean`？** | 会删掉 `.env`、`kb_data` 这些运行时文件，导致部署后服务异常。所以只 `reset --hard` 对齐代码，保护目录单独检查。 |
| **前端改了要重启后端吗？** | 不用。前端是挂载卷，覆盖 `static` 目录后刷新浏览器就生效；只有后端代码变化才 `up -d --build` 重建容器。 |
| **push 成功但线上没更新？** | 先去 Actions 看是不是红的。网络抖动会导致拉取代码那步失败，再 push 一次（或空提交）重新触发即可。 |
| **安全组/端口问题？** | 云服务器要在控制台放行端口，否则外网访问不通；但 `curl 127.0.0.1` 在服务器内部仍然能验证服务是否正常。 |
| **token 泄露了怎么办？** | Runner token 有时效，回 GitHub Runners 页面删除旧 Runner、重新生成 token 再注册即可，仓库不用删。 |

---

## 七、一页纸口诀（考前/上台前扫一眼）

```
三要素：谁触发(on) · 在哪跑(runs-on) · 干什么(steps)
四阶段：建仓库拿token → 装Runner → 写配置 → push验证
yml四块：name / on / runs-on / steps
steps四步：拉代码 → 同步前端 → 重建后端 → 验证上线   ← 12字口诀
label一致：config 的 --labels  =  yml 的 runs-on
先建目录：/opt/travel-data 要先 git init（脚本里有自举）
保护文件：.env / kb_data / static 不能丢，丢了就停部署
三大坑：root加RUNNER_ALLOW_RUNASROOT / 交互加--unattended / 端口要放行
```

---

## 八、演示动线（如果现场让你操作）

1. 本地改一行代码（或空提交）→ `git push origin main`（记得先清代理：见下方备注）。
2. 打开 GitHub 仓库 **Actions** 页，指着正在跑的工作流讲四个步骤名字。
3. 等变绿，展开第 4 步，读出四个 `HTTP 200`。
4. 浏览器刷新线上地址，指出改动已生效。

> **本项目 push 备注**：本机环境变量里有失效代理，直接用 `git push` 会 `Connection reset`。正确写法：
> ```bash
> env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY -u all_proxy -u ALL_PROXY git push origin main
> ```
> 偶发网络抖动失败时重推 2~3 次即可。

---

*配套文件：`CI-CD手搓速记.md`（考试从零手搓的详细命令）、`答辩演讲稿.md` 第七章（CI/CD 章节）。*
