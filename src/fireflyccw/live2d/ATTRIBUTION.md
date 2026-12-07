# Live2D 来源

本目录从旧 Firefly 项目迁移模型及必要的本地渲染依赖。运行时不读取旧项目目录。

| 资源 | 来源与说明 |
| --- | --- |
| `assets/live2d/firefly/` | `Scighost/Firefly`，commit `2d92ce5b2394cd993828b91afad6545156f14927`；上游署名 `bilibili@是依七哒`，个人学习和技术研究用途，禁止商业用途 |
| `assets/live2d/Core/live2dcubismcore.min.js` | Live2D Cubism Core；保留文件中的原始声明，适用 Live2D Proprietary Software License |
| `web/vendor/pixi.min.js` | PixiJS 6.5.10，MIT；保留文件中的原始声明 |
| `web/vendor/pixi-live2d-display-cubism4.min.js` | pixi-live2d-display 0.4.0，MIT；保留文件中的原始声明 |
| `model.py` | 从旧项目独立的 Live2D 清单模块迁移；上游代码许可见 `UPSTREAM-LICENSE` |

Live2D Core 许可：<https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html>
