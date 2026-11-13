# 鱼缸素材重建

`rebuild_tank_assets.py` 收录并完善了原先放在 `/tmp/hd_pipeline.py` 的处理流程。
这是离线工具，不启动工作台，也不读取工作台数据库。

依赖 Python 3.10+、NumPy、SciPy，以及带 `libvpx-vp9` 的 FFmpeg：

```sh
python -m pip install -r companion/tools/requirements-assets.txt
python -m companion.tools.rebuild_tank_assets --help
```

默认输入为 `companion/runtime/dsh-pet-hd/sources/`，其中必须保留原始
1280×720、24 fps MP4，以及 `watermark_mask_v5.mkv`。输入不使用桌宠的低分辨率 WebM。
FFmpeg 不在 PATH 时使用 `--ffmpeg` 指定可执行文件，Windows 同样适用。

先在独立目录试一个动作：

```sh
python -m companion.tools.rebuild_tank_assets \
  --out output/pet-matte-preview/webm \
  --names 待机呼吸休闲 --duration 5 --workers 1
```

确认连续播放、深浅背景下的边缘及发丝表现后，再重建完整动作。
去掉 `--duration` 输出完整时长；去掉 `--names` 处理已发布的全部动作。
`--out` 始终必填，避免预览时意外覆盖正式鱼缸素材。
需要正式替换时将输出目录指向 `companion/runtime/dsh-pet-hd/webm/`。

处理依次为：原视频去水印、HSV 生成前景/背景种子、轮廓附近估算连续透明度并去除混入的绿幕颜色、
以预乘透明度缩放、统一到 1280×720 画布、VP9 透明编码。人物站姿高度仍为约 533 像素，
不做 AI 超分或额外锐化，也不改变动作之间的原有构图。

`--edge-width` 控制参与重新估算的轮廓宽度（默认 2 个原始像素）；
`--noise-floor` 抑制压缩残留（默认 0.06），调得过高会损失细发丝；
`--crf` 默认 24。算法针对现有蓝白角色与绿幕，绿色服装或真正透明材质需要单独评估。
连续动画的最终视觉效果仍需检查，不能由一张静帧保证。

每个成品有同名 `.build.json`，记录脚本哈希、输入大小与时间、参数和输出帧数。
仅在这些信息一致时跳过；修改算法或参数后会重建，`--force` 可强制重建。
输出先写临时文件，编码失败保留旧素材并返回非零退出码。

离线回归检查：

```sh
python -m unittest companion.tests.test_tank_assets
```

## GPU 超分实验

`superresolve_tank_sample.py` 使用现有角色的原始 MP4，载入官方 Real-ESRGAN
预训练网络与权重，先做 4 倍 RGB 超分，再修复透明边缘，并分别编码 2 倍、4 倍成品。
动作帧率和原有站姿构图保持一致；2 倍成品从增强结果缩小得到。
本工具只生成指定目录的样片，不修改桌宠配置或鱼缸素材路径。

需要支持显卡的 PyTorch、NumPy、SciPy、Pillow 和 FFmpeg。5090 实验复用了已有的
PyTorch 2.11.0+cu128 环境，没有修改共享环境或安装系统软件。

```sh
python -m companion.tools.superresolve_tank_sample \
  --source companion/runtime/dsh-pet-hd/sources/待机呼吸休闲.mp4 \
  --mask companion/runtime/dsh-pet-hd/sources/watermark_mask_v5.mkv \
  --out output/pet-superres-preview \
  --cache output/pet-superres-models \
  --ffmpeg /path/to/ffmpeg \
  --model animevideo --gpu 0 --memory-gb 1.25 \
  --tile 192 --seconds 5 --scales 2 4
```

- `animevideo`：官方 `realesr-animevideov3`，线条较简洁。
- `anime6b`：官方 `RealESRGAN_x4plus_anime_6B`，用于比较纹理与线条保留。
- `--tile`：原始像素中的分块大小。不同网络使用不同的重叠边界，裁掉重叠区域后拼接。
- `--memory-gb`：限制 PyTorch 分配器占用；CUDA 上下文本身另有显存开销。
  共享服务器上先检查空闲显存，不能据此认为整个进程只占这个数。
- `--seconds`：仅处理开头指定秒数，默认 5 秒；输出预览不应直接当完整动作使用。
- `--full`：处理源视频的全部帧，用于确认样片后生成完整动作；优先于 `--seconds`。
- `--work-scale 2 --scales 2`：模型仍进行 4 倍增强，随后缩至 2 倍再抠图，
  减少完整动作的 CPU 处理时间；只需 2 倍成品时可用。默认在 4 倍分辨率抠图。

模型与网络定义首次从官方 GitHub 下载，缓存在 `--cache`。如果服务器不能访问
GitHub Releases，可先在能联网的机器从脚本记录的官方地址下载同名权重，再放入缓存。
工具直接加载官方网络定义，省略 BasicSR 训练和数据集模块的可选导入；不需要训练模型。
上游许可证一并保存在缓存中。每次实验输出 JSON，记录模型/代码 SHA256、参数、帧数、
耗时、GPU 名称与 PyTorch 显存分配峰值，便于复核。

超分会推测线条、平滑噪声，也可能简化花纹。判断结果时应保持两边显示尺寸一致，
同时比较透明背景上的完整动画，检查眨眼、转头、手部和裙摆，避免只凭首帧判断。

针对这套蓝白小鱼，抠图还会清理发丝空隙和脚间低饱和度的浅绿残留。
该步骤具有角色颜色假设，带绿色道具的动作需逐条检查，不能直接套用到绿色角色。
若已有超分样片只需验证这项修正，可使用 `clean_tank_preview.py`：

```sh
python -m companion.tools.clean_tank_preview \
  --source output/previous-preview.webm \
  --out output/cleaned-preview.webm --ffmpeg /path/to/ffmpeg
```

它会追加一次视频编码；新生成素材应直接使用已包含清理步骤的首遍处理链。
清理工具通过同名 `.webm.lock` 防止重复进程同时写入。若进程被强制结束而留下锁，
先核实锁中 PID 已结束，再删除本次实验的锁与 `.part.webm`，保留完整成品。
