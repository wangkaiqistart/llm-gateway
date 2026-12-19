# LLM Gateway 管理控制台原型

打开 `index.html` 即可运行。该原型使用浏览器内的模拟数据，不会连接当前 FastAPI 服务，也不会发送真实模型请求。

设计方向来自 `unslop` skill。控制台采用冷白石墨界面，颜色仅用于请求流向、状态和图表重点。主要入口是运行概览、模型路由、在线调试和调用日志。

## 交互重点

- 点击首页流向图中的应用、路由或模型节点可进入已筛选的调用日志
- 点击「趋势图」切换请求趋势
- 点击调用行查看执行时间线
- 点击「在线调试」使用模拟响应
- 模型、供应商、路由、Prompt、应用和 API Key 页面均有详情抽屉或编辑弹窗
- 修改供应商开关、路由权重、通知状态会保存在当前浏览器的 localStorage
- 日志和用量页支持 CSV 导出

## 后续接入

将 `app.js` 中的模拟数组替换成 FastAPI 管理 API 请求即可。建议先接入 `/admin/usage`、`/admin/routes` 和新增的供应商、模型、应用、Key 管理接口。

## 依赖与许可

本原型内联使用 Inter Variable 字体、Lucide 图标和 Lobe Icons 的供应商图标。完整许可信息在 `index.html` 文件末尾注释中。设计规范部分遵循 `unslop by Damir Sokolovsky (@heydamir)`，CC BY 4.0。
