# PDF 解锁小站

批量去掉 PDF 的**打开密码**（用户密码），输出无加密副本。支持整个文件夹上传，逐个显示结果，可单个下载或打包成 ZIP。

- 保留文字层、书签、页面尺寸
- 本身没密码的文件自动跳过；密码错误的单独列出
- 一个后端（Flask + PyMuPDF）同时提供接口和页面，所以**只部署一个服务就够用**

```
pdf_unlock_app.py      后端 + 页面服务（本地运行 & Render 都用它）
web/index.html         前端页面
web/config.js          前端配置（Netlify 部署时改这里的 apiBase）
启动工具.bat           Windows 一键启动（自动装依赖、自动开浏览器）
requirements.txt       Python 依赖
render.yaml            Render 一键部署蓝图
netlify.toml           Netlify 静态站配置
Procfile               通用 WSGI 启动命令
```

---

## 一、本机直接用（最快，5 秒）

1. 把整个文件夹放到桌面
2. 双击 **启动工具.bat**
3. 浏览器自动打开 `http://127.0.0.1:8765`，把 PDF 或文件夹拖进去，填密码，点「开始解密」

首次运行会自动 `pip install flask pymupdf`，需要联网一次；之后秒开。
不想装依赖也可以手动跑：`py -m pip install flask pymupdf` 然后 `py pdf_unlock_app.py`。

---

## 二、部署到 Render（推荐：前后端一起）

单服务模式，部署完一个 URL 就能用，不需要 Netlify。

1. 把这个文件夹推到 GitHub 仓库（私有仓库也行）
2. 打开 <https://dashboard.render.com> → **New** → **Blueprint**
3. 选中该仓库，Render 会自动读取 `render.yaml`，点 **Apply**
4. 等 2–4 分钟构建完成，得到 `https://pdf-unlock-xxxx.onrender.com`
5. 直接打开这个地址就是完整工具

可选环境变量（Render → Environment）：

| 变量 | 作用 | 默认 |
|---|---|---|
| `PDF_UNLOCK_MAX_MB` | 单次请求上传上限（MB） | 200 |
| `PDF_UNLOCK_TTL` | 结果保留秒数 | 3600 |
| `PDF_UNLOCK_PASSWORD` | 页面预填密码（公开站建议留空） | 空 |
| `PDF_UNLOCK_ORIGIN` | 允许跨域的前端来源，配 Netlify 时填其域名 | `*` |

免费版注意：15 分钟无访问会休眠，冷启动 30–50 秒；磁盘是临时的，实例重启后结果丢失（结果本来也只保留 1 小时）。

---

## 三、部署到 Netlify（只放前端）

Netlify 只能托管静态文件，跑不了 Python，所以它需要配合第二节的 Render 后端。

1. 先按第二节把后端部署好，拿到 `https://xxx.onrender.com`
2. 打开 `web/config.js`，把地址填进去：

```js
window.PDFUNLOCK_CONFIG = {
  apiBase: "https://xxx.onrender.com",   // ← 换成你的 Render 地址
  defaultPassword: "",
  privacyNote: "..."
};
```

3. 打开 <https://app.netlify.com/drop>，**把 `web` 文件夹整个拖进去**（不是项目根目录）
   或者连 Git 仓库部署，`netlify.toml` 里已经写好 `publish = "web"`
4. 拿到 `https://xxx.netlify.app`，即可使用

如果前端报 CORS，回 Render 把 `PDF_UNLOCK_ORIGIN` 改成 `https://xxx.netlify.app` 并重新部署。

---

## 四、接口（想自己接别的前端时用）

```
POST /api/decrypt          multipart: files[]=@a.pdf, password=xxx
GET  /api/download/<token>/<index>
GET  /api/zip/<token>
GET  /api/health
```

返回示例：

```json
{
  "token": "45ca78d1...",
  "items": [
    {"name": "补充侦查卷.pdf", "status": "ok", "msg": "已解密，共 128 页", "out": "补充侦查卷_解密.pdf", "size": 2451234},
    {"name": "普通.pdf", "status": "no_password", "msg": "文件本身未加密，已跳过"},
    {"name": "坏.pdf", "status": "fail", "msg": "密码错误或文件损坏"}
  ]
}
```

`status` 取值：`ok` / `no_password` / `fail` / `ignored`。

---

## 五、已知限制

- 只处理**打开密码**。那种能打开但禁止打印/复制的「权限密码」PDF，`needs_pass` 为 False，会被当作未加密跳过。
- 输出文件名统一加 `_解密` 后缀，同批重名自动加序号，不覆盖任何原文件。
- 全部处理在内存 + 临时目录完成，不写数据库；进程重启后旧链接失效，重新上传即可。
