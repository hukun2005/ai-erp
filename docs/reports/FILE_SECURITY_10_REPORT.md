# 文件安全彻底加固报告（企业交付质量提升 10.0 · P0）

## 1. 审计范围

- `backend/app/main.py`：`/uploads` 是否公开静态挂载。
- `backend/app/routers/uploads.py`、`backend/app/services/files.py`：文件保存、图片上传、路径生成。
- 全部附件读写链：单据识别照片（`inbound` / `purchase` / `sales`）、单据中心模板与生成件
  （`document_templates` / `word_templates` / `recognitions` / `generated`）、打印模板
  （`print_templates`）、客户订单收件箱（`order_intake`）、智能文档导入（`document_import`）、
  企业初始化（`onboarding`）、模板 Logo（`image`）。
- 前端全部 `/uploads` 引用方式：`frontend/src` 全文检索。
- 仓库内反向代理/部署配置（`*.conf` / `nginx` / `*.yml` / 脚本）中是否存在 `/uploads` 直出别名。
- 现有 `backend/tests` 中对 `/uploads` 的直接依赖。

## 2. 审计发现（修复前）

| 编号 | 位置 | 问题 | 影响 |
|---|---|---|---|
| F-01 | `backend/app/main.py:169` | `app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR))` 将整个上传目录公开挂载 | 任何拿到 URL 的人（含未登录）可直接下载任意模板、生成单据、导入原件、业务照片；无权限、无审计 |
| F-02 | `backend/app/services/files.py` | 文件以 `folder/yyyymm/uuid.ext` 保存，路径随机但无任何访问控制 | 只要 URL 泄露（浏览器历史、打印页、日志、转发）即可越权下载 |
| F-03 | 全部 `/uploads` 访问 | 无访问日志、无登录态校验、无账号禁用校验 | 无法追溯谁下载过什么；离职/禁用账号仍可访问 |
| F-04 | `backend/app/main.py` | 危险类型（HTML/SVG 等）若落入目录会被浏览器按页面/脚本执行 | 存储型 XSS 风险 |
| F-05 | 部署侧 | 仓库无 Nginx 配置；Vite 开发代理将 `/uploads` 透传后端 | 由后端统一治理即可覆盖当前所有部署形态 |

说明：修复前系统**没有**文件删除 HTTP 接口，也没有批量下载接口，因此不存在"删除被引用文件"或"批量打包下载"的既有入口；本次新增测试锁定"不得出现 DELETE /uploads 成功"的行为边界（无路由 → 405/404），避免后续误加无引用校验的删除入口。

## 3. 修复内容

### 3.1 取消公开静态挂载，统一鉴权访问入口

- `backend/app/main.py`：删除 `app.mount("/uploads", StaticFiles(...))`，改为注册
  `file_access.router`（`GET /uploads/{file_path:path}`）。文件落盘路径格式完全不变，
  **历史附件 URL 保持兼容**（仍为 `/uploads/<folder>/<yyyymm>/<uuid>.<ext>`），只是必须经过鉴权。

### 3.2 新增统一文件访问服务 `backend/app/routers/file_access.py`

1. **身份认证**：支持 `Authorization: Bearer` 或登录时下发的 HttpOnly 会话 Cookie
   `erp_upload_session`（`Path=/uploads`、`SameSite=Lax`、`HttpOnly`，HTTPS 部署可设
   `UPLOAD_COOKIE_SECURE=1` 启用 `Secure`）。账号被禁用或删除后 token 校验立即失败。
   - 为什么需要 Cookie：前端大量使用浏览器原生 `<img :src="/uploads/...">`、打印窗口与
     `el-image` 直接渲染业务照片/模板 Logo，这些请求无法携带 Authorization 头；Cookie 仅限
     `/uploads` 路径且 HttpOnly，不会暴露给 JS，也不会随 `/api` 请求发送。
2. **目录级权限（fail-closed）**：

| 目录 | 允许角色所需权限（任一） |
|---|---|
| `image`（模板 Logo 等品牌资源） | 任意已登录有效账号 |
| `inbound`（入库/采购来料识别照片） | `inbound:view` / `inbound:manage` / `warehouse:manage` / `purchase:receive` |
| `purchase` | `purchase:view` / `purchase:manage` / `purchase:approve` / `purchase:receive` / `requisition:view` / `requisition:manage` |
| `sales` | `sales:view` / `sales:manage` / `sales:approve` / `quote:view` / `quote:manage` / `outbound:view` / `outbound:manage` / `return:view` / `return:manage` |
| `document_templates` / `word_templates` / `recognitions` | `template:view` / `template:manage` / `document:view` / `document:manage` / `document:generate` / `document:print` |
| `generated` | `document:view` / `document:manage` / `document:generate` / `document:print` |
| `finance`（预留，当前无写入点） | `finance:*` / `payable:*` / `ledger:*` / `invoice:*` / `bank:*` / `period:manage` |
| `print_templates` | `template:view` / `template:manage` / `document:print` / `view:print` |
| `order_intake` | `order:intake` |
| `document_import` | `document:view` / `document:import` / `document:recognize` |
| `onboarding` | `onboarding:view` / `import` / `inventory` / `history` / `finance` / `review` / `activate` / `rollback` |
| 未登记目录 | 一律 403（即使管理员） |

3. **路径安全**：拒绝空字节、绝对路径、`..` 段、反斜杠变体；`resolve()` 后必须位于
   `UPLOAD_DIR` 之内；非文件返回 404。
4. **响应安全头**：`X-Content-Type-Options: nosniff`、`Cache-Control: private, no-store`、
   `Referrer-Policy: no-referrer`、`Content-Security-Policy: default-src 'none'; sandbox`。
5. **类型治理**：仅位图图片（png/jpg/jpeg/gif/webp/bmp/ico）允许 `inline` 展示；HTML/SVG/JS/
   XML/可执行文件等强制 `application/octet-stream` + `Content-Disposition: attachment`；
   其余文档（docx/xlsx/pdf 等）默认 `attachment` 下载。
6. **访问审计**：每次访问（成功 / 403 无权 / 401 未登录 / 404 不存在 / 400 非法路径）写审计
   `action="文件访问"`，记录用户名、角色、方法+路径、操作结果、状态码、IP、时间；复用审计哈希链，
   `verify_chain` 校验通过。

### 3.3 登录会话与退出

- `backend/app/routers/auth.py`：`/api/auth/login` 下发文件会话 Cookie；`/api/auth/me`、
  `/api/auth/menus` 为已登录老会话补发 Cookie（无需重新登录）；新增 `POST /api/auth/logout`
  清除 Cookie。
- `frontend/src/api/index.js` 新增 `authApi.logout`；`frontend/src/layouts/MainLayout.vue`
  退出登录时先调用后端清 Cookie，避免退出后浏览器仍能读取附件。

### 3.4 AI / 视觉识别附件边界

- `/api/vision/recognize` 仍按 `doc_type` 校验 `inbound:manage` / `purchase:manage` /
  `sales:manage` 等权限；识别产出的 `photo_path` 指向 `/uploads/...`，访问时继承同一套文件鉴权
  （测试已验证：销售账号调用入库识别被 403 拒绝；识别生成的照片未登录 401、无入库权限 403、
  管理员 200）。
- AI 服务读取文件均在服务端按业务对象解析本地路径，不通过公开 URL 获取。

## 4. 测试方法与结果

### 4.1 自动化测试 `backend/tests/test_file_security_10.py`（15 条，全部通过）

| 安全场景 | 测试用例 | 结果 |
|---|---|---|
| `/uploads` 不再是公开静态挂载 | `test_uploads_is_no_longer_public_static_mount` | 通过 |
| 未登录访问附件 → 拒绝 | `test_unauthenticated_access_denied` | 通过（401） |
| 有权限用户访问授权附件 → 允许 + 安全响应头 | `test_authorized_user_can_read_with_security_headers` | 通过（200） |
| 普通用户/质检访问无权单据附件 → 拒绝 | `test_role_without_folder_permission_is_denied` | 通过（403） |
| 销售用户访问财务附件 → 拒绝 | 同上（`finance/` 目录） | 通过（403） |
| 用户修改文件路径访问其他文件（IDOR）→ 拒绝/不存在 | `test_idor_guessing_or_switching_path_is_rejected` | 通过（403/404） |
| 已离职（禁用）/删除账号访问 → 拒绝 | `test_disabled_or_deleted_user_cannot_read_files` | 通过（401） |
| 路径穿越（`%2e%2e`、编码斜杠、反斜杠、空字节）→ 拒绝 | `test_path_traversal_and_invalid_paths_rejected` | 通过（400/404） |
| 未登记目录（含管理员）→ 拒绝 | `test_unknown_folder_denied_even_for_admin` | 通过（403） |
| 恶意 HTML/SVG/EXE → 强制二进制下载 | `test_dangerous_file_types_forced_as_attachment` | 通过 |
| 文件已删除/失效 → 404 | `test_missing_or_deleted_file_returns_404` | 通过 |
| 不暴露文件删除接口（防止绕过引用校验） | `test_no_public_file_delete_endpoint_exposed` | 通过（405） |
| 登录 Cookie 下发、退出清理、浏览器 `<img>` 可用 | `test_login_sets_upload_cookie_and_logout_clears_it` | 通过 |
| 历史附件 URL 兼容 | `test_historical_upload_urls_still_work_through_auth_route` | 通过 |
| AI 识别权限 + 识别照片继承文件鉴权 | `test_ai_vision_recognition_requires_permission_and_photos_inherit_file_auth` | 通过 |
| 访问留痕（成功/无权/不存在/匿名） | `test_file_access_is_audited_with_actor_file_and_result` | 通过 |

### 4.2 回归测试

- 相关后端套件（审计中心、单据中心、文档导入、企业初始化、订单收件箱、打印上传、打印、模板桥、
  视觉置信度、文件安全）：**100 passed**。
- 前端：`npm run lint` 通过、`npm run typecheck` 通过。

### 4.3 真实浏览器验证（Playwright Chromium，真实后端 + 前端）

| 检查项 | 实测结果 |
|---|---|
| 登录后 Cookie | `erp_upload_session` 已设置，`HttpOnly=true`，`Path=/uploads` |
| `document.cookie` 是否暴露 | 否 |
| `<img src="/uploads/image/202612/verify-logo.png">` | 加载成功（naturalWidth=1） |
| 带 Cookie fetch | 200，`content-type: image/png`、`nosniff`、`cache-control: private, no-store` |
| 不带 Cookie fetch | 401 |
| 管理员访问未登记目录 | 403 |
| 调用 `/api/auth/logout` 后 | Cookie 已清除，再访问返回 401 |

## 5. 失败项与未完成事项（如实声明）

1. **对象级数据权限**：当前系统是单企业实例，没有多租户表结构；文件访问做到"登录态 + 目录对应业务权限"，
   未做到"同一目录下按单据所属人/数据范围（data_scope）再细分"。有 data_scope 的场景仍由业务 API
   （如单据中心下载、订单收件箱下载接口）做对象级校验。
2. **多企业隔离**：仅在现有架构支持范围内验证（当前无 tenant_id 模型），未虚构多租户隔离。
3. **对象存储签名 URL**：当前为本地磁盘存储，未引入对象存储；采用短路径 HttpOnly Cookie 方案，
   未实现可撤销的短期签名 URL（如未来切换对象存储，应改为短期签名 + 权限校验 + 撤销策略）。
4. **文件删除**：系统当前没有文件删除接口，因此未新增"删除被引用文件保护"逻辑；若后续增加删除能力，
   必须复用本服务并校验业务引用。
5. **反向代理配置**：仓库内没有 Nginx 配置文件；若生产使用 Nginx，需要确保 `/uploads` 不配置
   `alias`/`root` 直出，而是反代到后端并透传 Cookie（当前 Vite 代理已验证可用）。
6. **`finance` 目录**：当前财务导出走内存响应不落盘，`finance/` 仅为预留映射与 fail-closed 验证；
   财务附件实际接口权限由财务模块自身鉴权保证。

## 6. 后续建议

1. 若引入多租户/对象存储：为文件增加 `tenant_id`、`owner_type/owner_id` 元数据表，访问时校验业务对象关联，
   并将本地磁盘迁移为对象存储 + 短期签名 URL。
2. 将文件访问审计接入管理员审计中心筛选维度（按目录、按结果统计）。
3. 在 Nginx/网关层补充安全响应头与 `/uploads` 反代示例文档。
