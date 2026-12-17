# KiCad AI Skill

在 Codex 里用中文说出电路需求，让它调用本机 KiCad，生成可编辑的原理图和 PCB，追踪引脚、复核接线、导出检查报告和打样文件。

**实测环境为 macOS、KiCad 10.0.8 和 Python 3。** 新建小板、封装、布局和打样打包依赖 Mac 版 KiCad 10 自带的 Python 与 pcbnew。只做文件检查和导出时，无需开启 IPC。其他系统尚未验证完整流程。

## 安装

先安装 [KiCad](https://www.kicad.org/download/)，保留标准符号库、封装库和 3D 模型。确保终端能执行 `python3` 和 `git`。

**用 Codex 安装**，直接发送下面这句话。

```text
帮我安装 https://github.com/clcmj/KiCad-AI-Skill 里的 KiCad Skill。
先检查仓库内容和本机已有的同名 Skill。未安装时，把仓库根目录安装为 kicad，确保 kicad/SKILL.md 存在。不要覆盖已有目录。装完运行 doctor 检查环境。
```

**用终端安装**，也可以运行以下命令。两种方式任选一种。

```bash
mkdir -p "$HOME/.agents/skills"
git clone https://github.com/clcmj/KiCad-AI-Skill.git "$HOME/.agents/skills/kicad"
python3 "$HOME/.agents/skills/kicad/scripts/kicad.py" doctor
```

不使用 Git 的读者可以下载 [kicad-skill.zip](https://github.com/clcmj/KiCad-AI-Skill/releases/latest/download/kicad-skill.zip)，将解压得到的 `kicad` 文件夹放入 `~/.agents/skills/`。避免嵌套成 `kicad/kicad/SKILL.md`。

在 Codex 新对话里输入 `$kicad`，选中 **KiCad 电路设计助手**。如果没有出现，重启 Codex 后再试。

## 第一次使用

打开一个空工作目录，先试一下随附的三针转接板。它有两组排针和一颗 4.7 kΩ 上拉电阻。

```text
$kicad 用 Skill 自带的 references/example.json 在当前工作目录生成双层转接板。
完成布局和布线后，检查 ERC、DRC 和图板一致性，列出 DATA 连接的全部引脚。
给我工程文件、检查报告和 3D 预览，先不要下单。
```

打开生成的 `SignalAdapter.kicad_pro`，核对 DATA 网络上的三个引脚，分别是 J1.2、J2.2 和 R1.2。示例的尺寸和报价仅供练习。

### 用自己的 DHT11 试试

```text
$kicad 我有一颗四脚 DHT11，准备通过短线接 ESP32-S3 的 3V3、GPIO4 和 GND。
请按我提供的引脚图、实物尺寸和固件核对脚序与上拉阻值，列出缺少的资料。
先生成可编辑的原理图，确认封装和接口方向后再做 PCB。
```

## 能做什么

| 任务 | 命令 | 支持范围 |
| --- | --- | --- |
| 检查环境与元件库 | `doctor`、`find`、`footprint` | 查看版本、库路径、焊盘、孔径与间距 |
| 生成设计 | `draft`、`make-footprint` | 根据明确的引脚和尺寸清单生成单页原理图、双层通孔小板或直插封装 |
| 核对接线 | `trace`、`review`、`check` | 网表端点、上拉、声明的电压范围、ERC、DRC 和图板一致性 |
| 查看和移动元件 | `board`、`move`、`live` | 读取已保存的板、在副本里移动元件，或通过 IPC 操作打开的 PCB |
| 导出与估价 | `export`、`cost`、`fab` | SVG、PNG、STEP、BOM、坐标、按本地报价估价、Gerber 和钻孔包 |

[设计流程和限制](references/workflow.md) · [引脚清单](references/example.json) · [封装尺寸示例](references/module.json) · [报价表示例](references/prices.csv)

## 直接运行脚本

在仓库根目录执行。不同阶段会生成独立目录，不会自动继承上一份草稿里的手工改动。

```bash
python3 scripts/kicad.py find DHT11
python3 scripts/kicad.py draft references/example.json --stage route --out ./outputs
python3 tests/smoke.py
```

测试会在临时目录创建示例工程，核对接线和估价，故意将示例电压改成 5 V 以验证越界检查，最后检查打样包。测试结束后清理临时目录。

## 实时操作与打样

- 实时连接是可选项。按 [SKILL.md](SKILL.md) 中的说明配置独立的 kicad-python 环境，再启用 KiCad API。`live --move` 默认只预览，附加 `--apply` 才会移动。移动后需检查走线，脚本不自动保存。
- 自动布局布线针对 1 至 12 个小型单单元器件的矩形双层通孔板，适合低速小电路。高速、射频、市电和复杂多层板超出该布局器的支持范围。
- `review` 只能核对给定的电气约束。出板前请确认器件方向、孔距、供电及板厂工艺，并用 Gerber 查看器复查。软件检查通过不代表实物已经验证。
