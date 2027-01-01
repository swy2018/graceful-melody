# 丝竹雅韵 · Windows 免费开源代码签名与商店分发配置说明

签名和商店流程需在相应平台完成验证。Windows 仍可能按其信誉策略显示提示。

## SignPath Foundation

1. 前往 [SignPath Foundation](https://signpath.org/) 免费申请开源项目代码签名（填写公开仓库地址 `https://github.com/swy2018/graceful-melody` 与 `GPL-3.0` 协议）。
2. 在 SignPath 控制台创建 Project `graceful-melody`、Policy `release-signing` 与 Artifact Configuration `windows-installer`。
3. 在 GitHub 仓库 **Settings → Secrets and variables → Actions** 中添加：
   - Secret: `SIGNPATH_API_TOKEN`
   - Variable: `SIGNPATH_ORG_ID`
   - Variable: `SIGNPATH_ENABLED = true`
4. 工作流以所选 Git 标签为准。签名任务读取同名 Release 中对应版本的 x64 安装包和同名 .exe.sha256，校验后经 GitHub Actions artifact 提交签名。若推送标签时附件尚未就绪，需待附件齐全后在相同标签上重跑。签名成功后会替换同名附件，须核实远端文件和签名。

## Microsoft Store

installer/msix/AppxManifest.xml 是清单模板。提交前需核对商店分配的身份和发布者、准备合规图标，在专用 MSIX 工作目录中放置清单和文件并完成商店验证。

## 本地自定义证书签名（如有自有 PFX 或加密狗）
设置环境变量 `SIGN_CERT_PFX_PATH`（及 `SIGN_CERT_PFX_PASSWORD`）或 `SIGN_CERT_THUMBPRINT` 后运行 `installer/build_installer_v2.py`，将自动调用 `installer/sign_artifact.ps1` 完成签名与验签。
