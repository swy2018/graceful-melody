/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Modular Native Qt6 Studio Component
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import Muse.Ui
import Muse.UiComponents
import MuseScore.AppShell
import MuseScore.NotationScene

Flickable {
    id: mode1Root
    required property var studio

    contentWidth: width
    contentHeight: omrCol.implicitHeight + 24
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

    ColumnLayout {
        id: omrCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12; spacing: 12

        // Card A: Direct Electronic Score Import (Stage 1 -> Stage 2 Fast Path)
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: elecIn.implicitHeight + 20
            radius: 8; color: mode1Root.studio.cardBg; border.width: 1; border.color: mode1Root.studio.lineCol

            ColumnLayout {
                id: elecIn
                anchors.fill: parent; anchors.margins: 10; spacing: 8

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Text {
                        Layout.fillWidth: true
                        text: mode1Root.studio.tr("已有电子乐谱？直接导入", "Open Existing Digital Score")
                        font.family: mode1Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode1Root.studio.textPrimary
                    }
                    Rectangle {
                        implicitWidth: openElecTxt.implicitWidth + 16; height: 28; radius: 6
                        color: openElecMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.cardBg
                        border.width: 1; border.color: mode1Root.studio.dark ? "#545D6E" : "#D4CCC0"
                        scale: openElecMa.pressed ? 0.96 : 1.0
                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                        Text { id: openElecTxt; anchors.centerIn: parent; text: mode1Root.studio.tr("打开电子谱…", "Open Score…"); font.family: mode1Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode1Root.studio.textPrimary }
                        MouseArea { id: openElecMa; objectName: "openElectronicScore"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode1Root.studio.controller.triggerOpenScore() }
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode1Root.studio.tr("支持 .mscz / .musicxml / .mxl；载入后可在右侧直接移调、转谱号、加提示音与拆合分谱。", "Supports .mscz / .musicxml / .mxl. Once loaded, use Edit & Split for transposition, cues, and parts.")
                    font.family: mode1Root.studio.uiFont; font.pixelSize: 12; color: mode1Root.studio.textSecondary
                }
            }
        }

        // Card B: Paper / PDF / Photo -> Electronic Score OMR
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: omrInner.implicitHeight + 24
            radius: 8; color: mode1Root.studio.cardBg; border.width: 1; border.color: mode1Root.studio.lineCol

            ColumnLayout {
                id: omrInner
                anchors.fill: parent; anchors.margins: 12; spacing: 10

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode1Root.studio.tr("纸质谱 / PDF / 拍照转电子谱（OMR）。结果仅供校订，请逐小节对照原稿后再排练。", "Paper / PDF / Photo to Electronic Score (OMR). Always proofread against the scan before rehearsal.")
                    font.family: mode1Root.studio.uiFont; font.pixelSize: 13; color: mode1Root.studio.textSecondary
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    QQC.TextField {
                        id: omrPathField
                        Layout.fillWidth: true; height: 34; readOnly: true
                        text: mode1Root.studio.controller.omrInputFilePath
                        onTextChanged: {
                            if (omrPgField) omrPgField.clear()
                            if (proOmrCard.canWarmup) mode1Root.studio.controller.warmupOmrProvider()
                        }
                        placeholderText: mode1Root.studio.tr("选择或拖入 PDF / PNG / JPG 扫描乐谱…", "Pick or drop PDF / image…")
                        font.family: mode1Root.studio.uiFont; font.pixelSize: 13; color: mode1Root.studio.textPrimary; placeholderTextColor: mode1Root.studio.textSecondary
                        background: Rectangle { color: mode1Root.studio.fieldBg; radius: 6; border.width: 1; border.color: mode1Root.studio.lineCol }
                    }
                    Rectangle {
                        implicitWidth: Math.max(66, pickOmrTxt.implicitWidth + 18); height: 34; radius: 6
                        color: pkOmrMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.chipBg; border.width: 1; border.color: mode1Root.studio.lineCol
                        Text { id: pickOmrTxt; anchors.centerIn: parent; text: mode1Root.studio.tr("浏览…", "Pick…"); font.family: mode1Root.studio.uiFont; font.pixelSize: 13; color: mode1Root.studio.textPrimary }
                        MouseArea {
                            id: pkOmrMa; objectName: "pickOmr"; anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onClicked: {
                                var p = mode1Root.studio.controller.pickLocalFile(mode1Root.studio.tr("选择待识别乐谱", "Select Score Scan"), "Score Scans (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
                                if (p.length > 0) mode1Root.studio.controller.omrInputFilePath = p
                            }
                        }
                    }
                }

                // Flagship Commercial GracefulOMR Pro Card (External Arms-Length Paid Interface: 3 Free Trials + Day/Month/Year License Keys)
                Rectangle {
                    id: proOmrCard
                    Layout.fillWidth: true
                    implicitHeight: proOmrCol.implicitHeight + 18
                    radius: 9
                    property bool pendingLicenseActivation: false
                    property bool showLicenseSwitchForm: false
                    property string lastSyncedEndpoint: ""
                    property string selectedPlan: "month"
                    readonly property bool selected: mode1Root.studio.omrEngine === "external_provider"
                    readonly property var pSt: mode1Root.studio.controller.omrProviderStatus || ({})
                    function planPriceText(code, fallbackZh, fallbackEn) {
                        const plans = (pSt && pSt.plans && pSt.plans.length) ? pSt.plans : []
                        for (let i = 0; i < plans.length; ++i) {
                            if (String(plans[i].code || "") === code) {
                                const cny = plans[i].price_cny
                                const usd = plans[i].price_usd
                                if (mode1Root.studio.zh && cny !== undefined && cny !== null) return "¥" + cny
                                if (!mode1Root.studio.zh && usd !== undefined && usd !== null) return "$" + Number(usd).toFixed(2)
                            }
                        }
                        return mode1Root.studio.zh ? fallbackZh : fallbackEn
                    }
                    readonly property string pMode: String(pSt.mode || (mode1Root.studio.controller.externalOmrReady ? "ready" : "unconfigured"))
                    readonly property bool isChecking: pMode === "checking"
                    readonly property bool isLicensed: Boolean(pSt.valid) && (pMode === "licensed" || pMode === "unrestricted")
                    readonly property bool isPermanentPlan: String(pSt.plan || "") === "operator" || pMode === "unrestricted"
                    readonly property bool showBuyAndInput: selected && !isChecking && (!isLicensed || showLicenseSwitchForm)
                    readonly property string activatedValidityText: {
                        if (isPermanentPlan) {
                            return mode1Root.studio.tr("永久有效 · 不限绑定设备", "Permanent · Unlimited workstations")
                        }
                        const rd = Number(pSt.remaining_days || 0)
                        const expRaw = String(pSt.expires_at || "")
                        const expDate = expRaw.length >= 10 ? expRaw.slice(0, 10) : ""
                        let rem = ""
                        if (rd > 0 && rd < 2) {
                            rem = mode1Root.studio.trFmt("剩余 %1 小时", "%1h remaining", [Math.max(1, Math.round(rd * 24))])
                        } else if (rd >= 2) {
                            rem = mode1Root.studio.trFmt("剩余 %1 天", "%1d remaining", [Math.ceil(rd)])
                        }
                        if (rem.length > 0 && expDate.length > 0) {
                            return rem + " · " + mode1Root.studio.trFmt("到期 %1", "Expires %1", [expDate])
                        }
                        if (rem.length > 0) return rem
                        if (expDate.length > 0) return mode1Root.studio.trFmt("到期 %1", "Expires %1", [expDate])
                        return mode1Root.studio.tr("首次云端识谱时开始计时", "Starts on first cloud OMR")
                    }
                    readonly property bool isTrial: pMode === "trial" && Number(pSt.trial_remaining !== undefined ? pSt.trial_remaining : 3) > 0
                    readonly property bool canWarmup: selected && (isLicensed || isTrial) && Boolean(pSt.configured) && String(mode1Root.studio.controller.omrInputFilePath || "").length > 0
                    onCanWarmupChanged: if (canWarmup) mode1Root.studio.controller.warmupOmrProvider()
                    readonly property bool isBlocked: pMode === "exhausted" || pMode === "expired_key" || pMode === "invalid_key" || pMode === "revoked_key" || pMode === "device_limit" || pMode === "invalid_endpoint" || pMode === "error" || (pMode === "trial" && Number(pSt.trial_remaining || 0) <= 0)
                    readonly property bool isOffline: pMode === "offline"
                    readonly property string badgeText: {
                        if (isChecking) return mode1Root.studio.tr("校验中…", "Verifying…")
                        if (Boolean(pSt.valid) && pMode === "unrestricted") return mode1Root.studio.tr("已授权", "Licensed")
                        if (Boolean(pSt.valid) && pMode === "licensed") {
                            if (isPermanentPlan) return mode1Root.studio.tr("永久授权", "Lifetime License")
                            const pl = mode1Root.studio.tr(String(pSt.plan_label_zh || "已激活"), String(pSt.plan_label_en || "Licensed"))
                            const rd = Number(pSt.remaining_days || 0)
                            if (rd > 0 && rd < 2) return pl + " · " + Math.max(1, Math.round(rd * 24)) + "h"
                            if (rd >= 2) return pl + " · " + Math.ceil(rd) + (mode1Root.studio.tr("天", "d"))
                            return pl
                        }
                        if (isTrial) {
                            const rem = Number(pSt.trial_remaining !== undefined ? pSt.trial_remaining : 3)
                            const lim = Number(pSt.trial_limit || 3)
                            return mode1Root.studio.trFmt("试用 %1/%2", "Trial %1/%2", [rem, lim])
                        }
                        if (pMode === "exhausted" || (pMode === "trial" && Number(pSt.trial_remaining || 0) <= 0)) return mode1Root.studio.tr("试用已用完", "Trial Used")
                        if (pMode === "expired_key") return mode1Root.studio.tr("授权已过期", "Expired")
                        if (pMode === "revoked_key") return mode1Root.studio.tr("授权已吊销", "Revoked")
                        if (pMode === "invalid_key") return mode1Root.studio.tr("激活码无效", "Invalid Code")
                        if (pMode === "device_limit") return mode1Root.studio.tr("设备数达上限", "Device Cap")
                        if (pMode === "invalid_endpoint") return mode1Root.studio.tr("地址无效", "Invalid URL")
                        if (pMode === "offline") return mode1Root.studio.tr("服务未连接", "Offline")
                        if (pMode === "error") return mode1Root.studio.tr("服务异常", "Error")
                        return mode1Root.studio.tr("含 3 次免费试用", "3 Free Trials")
                    }
                    color: selected ? mode1Root.studio.chipActiveBg : ((proMa.containsMouse || proCardSelectMa.containsMouse) ? mode1Root.studio.chipHover : mode1Root.studio.fieldBg)
                    border.width: selected ? 1.5 : 1
                    border.color: selected ? mode1Root.studio.chipActiveBorder : (isLicensed ? mode1Root.studio.okBorder : mode1Root.studio.lineCol)
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }

                    // B9: Whole-card click target when collapsed (HOMR selected) so clicking description also selects Pro
                    MouseArea {
                        id: proCardSelectMa
                        anchors.fill: parent
                        z: 5
                        visible: !proOmrCard.selected
                        enabled: !proOmrCard.selected && !mode1Root.studio.controller.sidecarBusy
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: mode1Root.studio.omrEngine = "external_provider"
                    }

                    ColumnLayout {
                        id: proOmrCol
                        anchors.fill: parent; anchors.margins: 10; spacing: 7

                        Item {
                            Layout.fillWidth: true
                            implicitHeight: proHeadRow.implicitHeight
                            RowLayout {
                                id: proHeadRow
                                anchors.fill: parent; spacing: 6
                                Text {
                                    Layout.fillWidth: true
                                    text: mode1Root.studio.tr("GracefulOMR Pro 旗舰引擎", "GracefulOMR Pro Flagship")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 13; font.bold: true
                                    color: proOmrCard.selected ? mode1Root.studio.chipActiveText : mode1Root.studio.textPrimary
                                    elide: Text.ElideRight
                                }
                                Rectangle {
                                    implicitWidth: proBadge.implicitWidth + 10; height: 20; radius: 10
                                    color: proOmrCard.isLicensed ? mode1Root.studio.okBg : (proOmrCard.isBlocked ? mode1Root.studio.chipActiveBg : mode1Root.studio.warnBg)
                                    border.width: 1; border.color: proOmrCard.isLicensed ? mode1Root.studio.okBorder : (proOmrCard.isBlocked ? mode1Root.studio.chipActiveBorder : mode1Root.studio.warnBorder)
                                    Text {
                                        id: proBadge; anchors.centerIn: parent
                                        text: proOmrCard.badgeText
                                        font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                                        color: proOmrCard.isLicensed ? mode1Root.studio.okText : (proOmrCard.isBlocked ? mode1Root.studio.chipActiveText : mode1Root.studio.warnText)
                                    }
                                }
                            }
                            MouseArea {
                                id: proMa; objectName: "engine_external_provider"
                                anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: mode1Root.studio.omrEngine = "external_provider"
                            }
                        }

                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: mode1Root.studio.tr("面向交响总谱、历史印本与手写乐谱的高精度识谱引擎；每台设备含 3 次免费试用（每次上限 10 页）。", "High-accuracy OMR for orchestral scores, archival scans, and manuscripts. Includes 3 free trials per device (up to 10 pages each).")
                            font.family: mode1Root.studio.uiFont; font.pixelSize: 11
                            color: mode1Root.studio.textSecondary
                        }

                        // Zero-Retention Privacy Assurance for Orchestra Librarians
                        Rectangle {
                            visible: proOmrCard.selected
                            Layout.fillWidth: true
                            implicitHeight: privTxt.implicitHeight + 8
                            radius: 5
                            color: mode1Root.studio.okBg
                            border.width: 1; border.color: mode1Root.studio.okBorder
                            Text {
                                id: privTxt
                                anchors.fill: parent; anchors.margins: 4
                                wrapMode: Text.WordWrap
                                text: mode1Root.studio.tr("隐私保护：仅上传所选页码，识别完成后立即销毁，绝不留存或用于训练。", "Zero Retention: Only selected pages are sent and deleted immediately after recognition—never stored or used for training.")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 10; font.bold: true
                                color: mode1Root.studio.okText
                            }
                        }

                        // Clean Activated License Status Card (replaces Afdian sales banner when licensed!)
                        Rectangle {
                            id: activatedLicenseCard
                            objectName: "activatedLicenseCard"
                            visible: proOmrCard.selected && proOmrCard.isLicensed
                            Layout.fillWidth: true
                            implicitHeight: actLicCol.implicitHeight + 14
                            radius: 6
                            color: mode1Root.studio.okBg
                            border.width: 1; border.color: mode1Root.studio.okBorder

                            ColumnLayout {
                                id: actLicCol
                                anchors.fill: parent; anchors.margins: 7
                                spacing: 3

                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    text: {
                                        const actLbl = mode1Root.studio.tr("已激活", "Activated")
                                        const planLbl = proOmrCard.pMode === "unrestricted"
                                            ? mode1Root.studio.tr("已授权", "Licensed")
                                            : (proOmrCard.isPermanentPlan
                                               ? mode1Root.studio.tr("永久授权", "Lifetime License")
                                               : (String(proOmrCard.pSt.plan_label_zh || "").length > 0 || String(proOmrCard.pSt.plan_label_en || "").length > 0
                                                  ? mode1Root.studio.tr(String(proOmrCard.pSt.plan_label_zh || ""), String(proOmrCard.pSt.plan_label_en || ""))
                                                  : ""))
                                        const segs = ["✓ " + actLbl]
                                        if (planLbl.length > 0 && planLbl !== actLbl) segs.push(planLbl)
                                        segs.push(proOmrCard.activatedValidityText)
                                        return segs.join(" · ")
                                    }
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                                    color: mode1Root.studio.okText
                                }

                                Text {
                                    visible: String(proOmrCard.pSt.masked_key || "").length > 0 || (!proOmrCard.isPermanentPlan && Number(proOmrCard.pSt.max_devices || 0) > 0)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    text: {
                                        let parts = []
                                        if (String(proOmrCard.pSt.masked_key || "").length > 0) {
                                            parts.push(mode1Root.studio.tr("当前激活码：", "Active code: ") + String(proOmrCard.pSt.masked_key || ""))
                                        }
                                        if (!proOmrCard.isPermanentPlan && Number(proOmrCard.pSt.max_devices || 0) > 0) {
                                            parts.push(mode1Root.studio.trFmt("已绑定 %1/%2 台设备", "%1/%2 workstations bound", [Number(proOmrCard.pSt.bound_devices || 0), Number(proOmrCard.pSt.max_devices || 2)]))
                                        }
                                        return parts.join(" · ")
                                    }
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 10
                                    color: mode1Root.studio.textSecondary
                                }
                            }
                        }

                        // Pricing Reference Strip (Day ¥28 · Month ¥58 · Year ¥598)
                        RowLayout {
                            visible: proOmrCard.showBuyAndInput
                            Layout.fillWidth: true; spacing: 5
                            Repeater {
                                model: [
                                    { code: "day", zh: "天卡", en: "Day", fz: "¥28", fe: "$4.99" },
                                    { code: "month", zh: "月卡", en: "Month", fz: "¥58", fe: "$9.99" },
                                    { code: "year", zh: "年卡", en: "Year", fz: "¥598", fe: "$99.99" }
                                ]
                                delegate: Rectangle {
                                    id: planPill
                                    required property var modelData
                                    readonly property bool active: proOmrCard.selectedPlan === modelData.code
                                    Layout.fillWidth: true; height: 26; radius: 6; clip: true
                                    color: active ? mode1Root.studio.chipHover : mode1Root.studio.cardBg
                                    border.width: 1; border.color: active ? mode1Root.studio.accentCol : mode1Root.studio.lineCol
                                    Text {
                                        anchors.centerIn: parent
                                        width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                        text: (mode1Root.studio.tr(planPill.modelData.zh, planPill.modelData.en)) + " " + proOmrCard.planPriceText(planPill.modelData.code, planPill.modelData.fz, planPill.modelData.fe)
                                        font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: planPill.active
                                        color: planPill.active ? mode1Root.studio.accentCol : mode1Root.studio.textPrimary
                                    }
                                    MouseArea {
                                        id: planPillMa; objectName: "plan_" + planPill.modelData.code
                                        anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor
                                        onClicked: proOmrCard.selectedPlan = planPill.modelData.code
                                    }
                                }
                            }
                        }

                        // Official Afdian Activation-Code Store CTA (opens https://afdian.com/a/swy2026)
                        Rectangle {
                            visible: proOmrCard.showBuyAndInput
                            Layout.fillWidth: true; implicitHeight: Math.max(34, afdianStoreTxt.implicitHeight + 12); radius: 6; clip: true
                            color: afdianStoreMa.containsMouse ? mode1Root.studio.accentHover : mode1Root.studio.accentCol
                            scale: afdianStoreMa.pressed ? 0.985 : 1.0
                            Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                            Text {
                                id: afdianStoreTxt
                                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 8; anchors.rightMargin: 8
                                horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                                text: mode1Root.studio.tr("前往爱发电获取激活码", "Get Activation Code")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF"
                            }
                            MouseArea {
                                id: afdianStoreMa; objectName: "openAfdianStoreBtn"
                                anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    mode1Root.studio.controller.openExternalUrl("https://afdian.com/a/swy2026")
                                    mode1Root.studio.releaseEditorFocus()
                                }
                            }
                        }

                        Text {
                            visible: proOmrCard.showBuyAndInput
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            text: mode1Root.studio.tr("下单后自动发放激活码，粘贴至下方即可生效（每码支持 2 台设备）。", "Your activation code is delivered automatically after checkout. Paste below to activate (up to 2 devices).")
                            font.family: mode1Root.studio.uiFont; font.pixelSize: 10
                            color: mode1Root.studio.textSecondary
                        }

                        // Inline Activation Code & Endpoint Panel when Flagship selected
                        ColumnLayout {
                            visible: proOmrCard.selected
                            Layout.fillWidth: true; spacing: 6

                            Text {
                                visible: proOmrCard.isChecking
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: mode1Root.studio.tr("正在校验已保存的激活码…", "Verifying saved activation code…")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 11
                                color: mode1Root.studio.textSecondary
                            }

                            Text {
                                visible: !proOmrCard.isLicensed && String(proOmrCard.pSt.masked_key || "").length > 0
                                Layout.fillWidth: true; elide: Text.ElideRight
                                text: (mode1Root.studio.tr("当前激活码：", "Active code: ")) + String(proOmrCard.pSt.masked_key || "")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode1Root.studio.textPrimary
                            }

                            Text {
                                visible: (proOmrCard.isBlocked || proOmrCard.isOffline) && String(proOmrCard.pSt.message || "").length > 0
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: String(proOmrCard.pSt.message || "")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                                color: proOmrCard.isBlocked ? (mode1Root.studio.dark ? "#FF8A80" : "#B42318") : mode1Root.studio.warnText
                            }

                            // 1-Click Fallback to Free Offline HOMR whenever Pro is unavailable/exhausted
                            Rectangle {
                                visible: proOmrCard.isBlocked || proOmrCard.isOffline || (!mode1Root.studio.controller.externalOmrReady && proOmrCard.pMode === "unconfigured")
                                Layout.fillWidth: true; implicitHeight: Math.max(30, fallbackHomrTxt.implicitHeight + 10); radius: 5; clip: true
                                color: fallbackHomrMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.cardBg
                                border.width: 1; border.color: mode1Root.studio.lineCol
                                Text {
                                    id: fallbackHomrTxt
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                    anchors.leftMargin: 8; anchors.rightMargin: 8
                                    horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                                    text: mode1Root.studio.tr("改用离线基础识谱 (HOMR)", "Switch to Offline HOMR")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true
                                    color: mode1Root.studio.textPrimary
                                }
                                MouseArea {
                                    id: fallbackHomrMa; objectName: "fallbackToHomrBtn"
                                    anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: mode1Root.studio.omrEngine = "homr"
                                }
                            }

                            RowLayout {
                                visible: proOmrCard.showBuyAndInput || (proOmrCard.selected && mode1Root.studio.showEndpointConfig)
                                Layout.fillWidth: true; spacing: 5
                                QQC.TextField {
                                    id: licenseKeyField; objectName: "licenseKeyField"
                                    enabled: !mode1Root.studio.controller.sidecarBusy
                                    Layout.fillWidth: true; height: 30
                                    placeholderText: mode1Root.studio.tr("粘贴爱发电下发的激活码 (GMPRO-…)", "Paste activation code (GMPRO-…)")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 12; color: mode1Root.studio.textPrimary; placeholderTextColor: mode1Root.studio.textSecondary
                                    background: Rectangle { color: mode1Root.studio.cardBg; radius: 5; border.width: 1; border.color: licenseKeyField.activeFocus ? mode1Root.studio.accentCol : mode1Root.studio.lineCol }
                                    onAccepted: {
                                        if (actLicBtn.ready) {
                                            const epArg = (providerEndpointField.visible ? providerEndpointField.text.trim() : "")
                                            proOmrCard.pendingLicenseActivation = licenseKeyField.text.trim().length > 0
                                            mode1Root.studio.controller.activateOmrLicense(epArg, licenseKeyField.text)
                                        }
                                        mode1Root.studio.releaseEditorFocus()
                                    }
                                    Keys.onEscapePressed: mode1Root.studio.releaseEditorFocus()
                                }
                                Rectangle {
                                    id: actLicBtn
                                    implicitWidth: Math.max(68, actLicTxt.implicitWidth + 16); height: 30; radius: 5
                                    readonly property bool ready: !mode1Root.studio.controller.sidecarBusy && (licenseKeyField.text.trim().length > 0 || (providerEndpointField.visible && providerEndpointField.text.trim().length > 0))
                                    opacity: ready ? 1.0 : 0.45
                                    color: actLicMa.containsMouse ? mode1Root.studio.accentHover : mode1Root.studio.accentCol
                                    Text {
                                        id: actLicTxt
                                        anchors.centerIn: parent
                                        text: (licenseKeyField.text.trim().length > 0 || !providerEndpointField.visible)
                                              ? (mode1Root.studio.tr("立即激活", "Activate"))
                                              : (mode1Root.studio.tr("连接节点", "Connect"))
                                        font.family: mode1Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF"
                                    }
                                    MouseArea {
                                        id: actLicMa; objectName: "activateLicenseBtn"; anchors.fill: parent; enabled: actLicBtn.ready; hoverEnabled: true; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        onClicked: {
                                            const epArg = (providerEndpointField.visible ? providerEndpointField.text.trim() : "")
                                            proOmrCard.pendingLicenseActivation = licenseKeyField.text.trim().length > 0
                                            mode1Root.studio.controller.activateOmrLicense(epArg, licenseKeyField.text)
                                            mode1Root.studio.releaseEditorFocus()
                                        }
                                    }
                                }
                            }

                            Connections {
                                target: mode1Root.studio.controller
                                function onExtensionsStateChanged() {
                                    const syncedEp = String((mode1Root.studio.controller.omrProviderStatus && mode1Root.studio.controller.omrProviderStatus.endpoint) ? mode1Root.studio.controller.omrProviderStatus.endpoint : "")
                                    // B5: Only sync when remote/saved endpoint actually changed, never wiping user input with empty cold-start value
                                    if (syncedEp !== proOmrCard.lastSyncedEndpoint) {
                                        proOmrCard.lastSyncedEndpoint = syncedEp
                                        if (!providerEndpointField.activeFocus && (syncedEp.length > 0 || providerEndpointField.text.trim().length === 0)) {
                                            providerEndpointField.text = syncedEp
                                        }
                                    }
                                    if (proOmrCard.pendingLicenseActivation && mode1Root.studio.controller.omrProviderStatus && mode1Root.studio.controller.omrProviderStatus.valid === true && (mode1Root.studio.controller.omrProviderStatus.mode === "licensed" || mode1Root.studio.controller.omrProviderStatus.mode === "unrestricted")) {
                                        licenseKeyField.text = ""
                                        proOmrCard.pendingLicenseActivation = false
                                        proOmrCard.showLicenseSwitchForm = false
                                    }
                                }
                                function onSidecarStateChanged() {
                                    if (!mode1Root.studio.controller.sidecarBusy && proOmrCard.pendingLicenseActivation) {
                                        proOmrCard.pendingLicenseActivation = false
                                    }
                                }
                            }

                            RowLayout {
                                visible: proOmrCard.isLicensed
                                Layout.fillWidth: true; spacing: 6
                                Text {
                                    text: proOmrCard.showLicenseSwitchForm
                                          ? mode1Root.studio.tr("▾ 收起续费 / 换码", "▾ Hide Renew / Switch")
                                          : mode1Root.studio.tr("▸ 续费 / 更换激活码", "▸ Renew / Switch Code")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11
                                    color: proOmrCard.showLicenseSwitchForm ? mode1Root.studio.accentCol : mode1Root.studio.textSecondary
                                    MouseArea {
                                        objectName: "toggleLicenseSwitchBtn"
                                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                        onClicked: proOmrCard.showLicenseSwitchForm = !proOmrCard.showLicenseSwitchForm
                                    }
                                }
                                Item { Layout.fillWidth: true }
                            }

                            RowLayout {
                                Layout.fillWidth: true; spacing: 6
                                Text {
                                    text: mode1Root.studio.showEndpointConfig ? (mode1Root.studio.tr("▾ 隐藏自定义引擎节点", "▾ Hide Custom Node")) : (mode1Root.studio.tr("▸ 高级：自定义引擎节点", "▸ Advanced: Custom Node"))
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11; color: mode1Root.studio.showEndpointConfig ? mode1Root.studio.accentCol : mode1Root.studio.textSecondary
                                    MouseArea { objectName: "toggleEndpointCfg"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode1Root.studio.showEndpointConfig = !mode1Root.studio.showEndpointConfig }
                                }
                                Item { Layout.fillWidth: true }
                                Text {
                                    visible: Boolean(proOmrCard.pSt.has_license_key)
                                    opacity: !mode1Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                                    text: mode1Root.studio.tr("清除密钥", "Clear Key")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11; color: mode1Root.studio.textSecondary
                                    MouseArea { objectName: "clearLicenseBtn"; anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode1Root.studio.controller.clearOmrLicense() }
                                }
                                Text {
                                    opacity: !mode1Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                                    text: mode1Root.studio.tr("刷新额度", "Refresh")
                                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11; font.bold: true; color: mode1Root.studio.textPrimary
                                    MouseArea { objectName: "refreshLicenseBtn"; anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: mode1Root.studio.controller.refreshOmrProviderStatus() }
                                }
                            }

                            QQC.TextField {
                                id: providerEndpointField; objectName: "providerEndpointField"
                                visible: mode1Root.studio.showEndpointConfig
                                enabled: !mode1Root.studio.controller.sidecarBusy
                                Layout.fillWidth: true; height: 30
                                Component.onCompleted: {
                                    const ep = String(proOmrCard.pSt.endpoint || "")
                                    proOmrCard.lastSyncedEndpoint = ep
                                    text = ep
                                }
                                placeholderText: mode1Root.studio.tr("自定义服务地址 (https://…)", "Custom endpoint URL (https://…)")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 11; color: mode1Root.studio.textPrimary; placeholderTextColor: mode1Root.studio.textSecondary
                                background: Rectangle { color: mode1Root.studio.cardBg; radius: 5; border.width: 1; border.color: providerEndpointField.activeFocus ? mode1Root.studio.accentCol : mode1Root.studio.lineCol }
                                onAccepted: {
                                    if (actLicBtn.ready) {
                                        proOmrCard.pendingLicenseActivation = licenseKeyField.text.trim().length > 0
                                        mode1Root.studio.controller.activateOmrLicense(providerEndpointField.text.trim(), licenseKeyField.text)
                                    }
                                    mode1Root.studio.releaseEditorFocus()
                                }
                                Keys.onEscapePressed: mode1Root.studio.releaseEditorFocus()
                            }
                        }
                    }
                }

                // Single Built-in Open-Source OMR Baseline (HOMR ONNX)
                Rectangle {
                    id: homrCard
                    Layout.fillWidth: true
                    implicitHeight: homrRow.implicitHeight + 16
                    radius: 8
                    readonly property bool selected: mode1Root.studio.omrEngine === "homr"
                    color: selected ? mode1Root.studio.chipActiveBg : (homrMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.chipBg)
                    border.width: selected ? 1.5 : 1
                    border.color: selected ? mode1Root.studio.chipActiveBorder : mode1Root.studio.lineCol
                    scale: homrMa.pressed ? 0.98 : 1.0
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                    Behavior on color { ColorAnimation { duration: 130; easing.type: Easing.OutCubic } }

                    RowLayout {
                        id: homrRow
                        anchors.fill: parent; anchors.margins: 9; spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: mode1Root.studio.tr("HOMR 离线基础识谱", "HOMR Offline Basic")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 12; font.bold: true
                                color: homrCard.selected ? mode1Root.studio.chipActiveText : mode1Root.studio.textPrimary
                            }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: mode1Root.studio.tr("纯本机离线运行，适合清晰印刷的单声部短谱；交响总谱、历史印本或手写谱建议使用上方 GracefulOMR Pro。", "Runs offline for clean single-staff prints. Use GracefulOMR Pro above for orchestral scores, archival scans, or manuscripts.")
                                font.family: mode1Root.studio.uiFont; font.pixelSize: 11; color: mode1Root.studio.textSecondary
                            }
                        }
                    }
                    MouseArea {
                        id: homrMa; objectName: "engine_homr"
                        anchors.fill: parent; enabled: !mode1Root.studio.controller.sidecarBusy; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: mode1Root.studio.omrEngine = "homr"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Text { text: mode1Root.studio.tr("页码:", "Pages:"); font.family: mode1Root.studio.uiFont; font.pixelSize: 13; color: mode1Root.studio.textPrimary }
                    QQC.TextField {
                        id: omrPgField; enabled: !mode1Root.studio.controller.sidecarBusy; objectName: "omrPages"; Layout.fillWidth: true; height: 32; text: ""
                        placeholderText: mode1Root.studio.tr("留空=全部页，如 1 或 1-3", "Blank = all pages (e.g. 1-3)")
                        font.family: mode1Root.studio.uiFont; font.pixelSize: 12; color: mode1Root.studio.textPrimary; placeholderTextColor: mode1Root.studio.textSecondary
                        background: Rectangle { color: mode1Root.studio.fieldBg; radius: 6; border.width: 1; border.color: omrPgField.activeFocus ? mode1Root.studio.accentCol : mode1Root.studio.lineCol }
                        onAccepted: mode1Root.studio.releaseEditorFocus()
                        Keys.onEscapePressed: mode1Root.studio.releaseEditorFocus()
                    }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Repeater {
                        model: [
                            { val: "", zh: "全部页", en: "All" },
                            { val: "1", zh: "仅第 1 页", en: "Page 1" },
                            { val: "1-3", zh: "第 1-3 页", en: "Pages 1-3" }
                        ]
                        delegate: Rectangle {
                            id: pgChip
                            required property var modelData
                            readonly property bool act: omrPgField.text.trim() === modelData.val
                            Layout.fillWidth: true; height: 26; radius: 5; clip: true
                            color: act ? mode1Root.studio.accentCol : (pgMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.chipBg)
                            border.width: 1; border.color: act ? mode1Root.studio.accentCol : mode1Root.studio.lineCol
                            Text { anchors.centerIn: parent; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: mode1Root.studio.tr(pgChip.modelData.zh, pgChip.modelData.en); font.family: mode1Root.studio.uiFont; font.pixelSize: 12; font.bold: pgChip.act; color: pgChip.act ? "#FFFFFF" : mode1Root.studio.textPrimary }
                            MouseArea { id: pgMa; enabled: !mode1Root.studio.controller.sidecarBusy; objectName: "omrPage" + pgChip.modelData.val; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: omrPgField.text = pgChip.modelData.val }
                        }
                    }
                }

                // Helpful tip when a multi-page PDF is selected with blank (all-pages) range
                Text {
                    objectName: "pdfAllPagesHint"
                    visible: mode1Root.studio.controller.omrInputFilePath.toLowerCase().endsWith(".pdf") && omrPgField.text.trim().length === 0
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    text: mode1Root.studio.tr("页码留空将识别全部页面；较长 PDF 建议先试识第 1 页。", "Leave blank to scan all pages. For long PDFs, try Page 1 first.")
                    font.family: mode1Root.studio.uiFont; font.pixelSize: 10; color: mode1Root.studio.textSecondary
                }

                GracefulMelodyStudioCheckBox { studio: mode1Root.studio; id: pencChk; Layout.fillWidth: true; enabled: !mode1Root.studio.controller.sidecarBusy; objectName: "pencChk"; visible: mode1Root.studio.omrEngine !== "handwritten_tier3" && mode1Root.studio.omrEngine !== "jianpu_omr" && mode1Root.studio.omrEngine !== "external_provider"; text: mode1Root.studio.tr("自动淡化铅笔弓法与指法批注", "Clean pencil annotations"); checked: true; onClicked: checked = !checked }
                GracefulMelodyStudioCheckBox { studio: mode1Root.studio; id: sglChk; Layout.fillWidth: true; enabled: !mode1Root.studio.controller.sidecarBusy; objectName: "sglChk"; visible: mode1Root.studio.omrEngine !== "handwritten_tier3" && mode1Root.studio.omrEngine !== "jianpu_omr" && mode1Root.studio.omrEngine !== "external_provider"; text: mode1Root.studio.tr("强制单声部分谱模式", "Force single-part"); checked: false; onClicked: checked = !checked }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: Math.max(38, scanNowTxt.implicitHeight + 12); radius: 6; clip: true
                        readonly property bool readyToScan: !mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrInputFilePath.length > 0
                        opacity: readyToScan ? 1.0 : 0.5
                        color: goOmrMa.containsMouse ? mode1Root.studio.accentHover : mode1Root.studio.accentCol
                        Text {
                            id: scanNowTxt
                            anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                            anchors.leftMargin: 8; anchors.rightMargin: 8
                            horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                            text: mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrActiveJobId.length > 0
                                ? mode1Root.studio.trFmt("识谱中 %1%…", "Scanning %1%…", [mode1Root.studio.controller.omrProgress])
                                : (mode1Root.studio.omrEngine === "external_provider"
                                    ? (mode1Root.studio.tr("开始 Pro 识谱", "Start Pro OMR"))
                                    : (mode1Root.studio.tr("开始离线识谱", "Start Offline OMR")))
                            font.family: mode1Root.studio.uiFont; font.pixelSize: 14; font.bold: true; color: "#FFFFFF"
                        }
                        MouseArea {
                            id: goOmrMa; objectName: "scanNow"; anchors.fill: parent; hoverEnabled: true; enabled: !mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrInputFilePath.length > 0; cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                mode1Root.studio.controller.runOmrScan(mode1Root.studio.controller.omrInputFilePath, mode1Root.studio.omrEngine, omrPgField.text, pencChk.checked, sglChk.checked)
                                mode1Root.studio.releaseEditorFocus()
                            }
                        }
                    }
                    Rectangle {
                        visible: mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrActiveJobId.length > 0
                        implicitWidth: Math.max(66, cancelScanTxt.implicitWidth + 18); height: 38; radius: 6
                        color: mode1Root.studio.chipBg; border.width: 1; border.color: "#C42B1C"
                        Text { id: cancelScanTxt; anchors.centerIn: parent; text: mode1Root.studio.tr("取消", "Cancel"); font.family: mode1Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#C42B1C" }
                        MouseArea { objectName: "cancelScan"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: mode1Root.studio.controller.cancelOmrScan() }
                    }
                }

                // Live OMR page/strip progress bar + cold-start wake hint
                QQC.ProgressBar {
                    visible: mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrActiveJobId.length > 0 && mode1Root.studio.controller.omrProgress > 0
                    Layout.fillWidth: true
                    from: 0; to: 100
                    value: mode1Root.studio.controller.omrProgress
                }

                Text {
                    objectName: "omrLiveProgressHint"
                    visible: mode1Root.studio.controller.sidecarBusy && mode1Root.studio.controller.omrActiveJobId.length > 0 && mode1Root.studio.controller.sidecarMessage.length > 0
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: mode1Root.studio.controller.sidecarMessage
                    font.family: mode1Root.studio.uiFont; font.pixelSize: 11
                    color: mode1Root.studio.textSecondary
                }

                // Side-by-side Original Scan Compare Toggle Card (supports multi-page PDF + Images!)
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(36, cmpScanTxt.implicitHeight + 12); radius: 6; clip: true
                    color: mode1Root.studio.controller.showOmrCompare ? "#246644" : (cmpMa.containsMouse ? mode1Root.studio.chipHover : mode1Root.studio.chipBg)
                    border.width: 1; border.color: mode1Root.studio.controller.showOmrCompare ? "#246644" : mode1Root.studio.lineCol
                    Text {
                        id: cmpScanTxt
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 8; anchors.rightMargin: 8
                        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        text: mode1Root.studio.controller.showOmrCompare
                              ? (mode1Root.studio.tr("✓ 收起原稿对照", "✓ Hide Compare"))
                              : (mode1Root.studio.tr("打开原稿对照", "Open Original Compare"))
                        font.family: mode1Root.studio.uiFont; font.pixelSize: 13; font.bold: mode1Root.studio.controller.showOmrCompare
                        color: mode1Root.studio.controller.showOmrCompare ? "#FFFFFF" : mode1Root.studio.textPrimary
                    }
                    MouseArea {
                        id: cmpMa; objectName: "compareScan"; enabled: !mode1Root.studio.controller.sidecarBusy; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (mode1Root.studio.controller.showOmrCompare) {
                                mode1Root.studio.controller.showOmrCompare = false
                            } else if (mode1Root.studio.controller.omrPreviewImagePath.length > 0) {
                                mode1Root.studio.controller.showOmrCompare = true
                            } else if (mode1Root.studio.controller.omrInputFilePath.length > 0) {
                                mode1Root.studio.controller.openCompareScanFile(mode1Root.studio.controller.omrInputFilePath)
                            } else {
                                var scan = mode1Root.studio.controller.pickLocalFile(mode1Root.studio.tr("选择原稿 PDF 或图片用于多页对照", "Select Original Scan PDF or Image"), "Scans (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
                                if (scan.length > 0) mode1Root.studio.controller.openCompareScanFile(scan)
                            }
                        }
                    }
                }
            }
        }
    }
}
