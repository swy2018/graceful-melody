/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) v0.5.0 — Full-Window Centered About & Streaming GitHub Updater Modal
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import MuseScore.AppShell

Rectangle {
    id: root

    visible: gm.showAboutModal
    focus: visible
    color: Qt.rgba(0, 0, 0, 0.48)

    onVisibleChanged: {
        if (visible) {
            forceActiveFocus()
            if (!gm.checkingUpdate && gm.updateInfo.latestVersion === undefined && gm.updateInfo.error === undefined && gm.updateInfo.noReleaseInChannel !== true) {
                gm.checkForUpdates(root.updateChannel)
            }
        }
    }

    Keys.onEscapePressed: gm.showAboutModal = false

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

    objectName: "aboutOverlay"
    readonly property bool isPrereleaseBuild: String(gm.appVersion || "").indexOf("-") >= 0
    readonly property string updateChannel: gm.updateInfo.channel || (isPrereleaseBuild ? "beta" : "stable")
    readonly property bool canCheck: !gm.checkingUpdate && !gm.downloadingUpdate

    readonly property string lang: gm.langCode || (gm.isZhLang ? "zh_CN" : "en")
    readonly property bool zh: gm.isZhLang
    readonly property bool dark: gm.isDarkMode
    readonly property string uiFont: gm.uiFontFamily || ""
    function tr(zhText, enText) {
        if (typeof gm.trPair === "function") return gm.trPair(root.lang, zhText, enText)
        return root.zh ? zhText : enText
    }
    function trFmt(zhText, enText, args) {
        if (typeof gm.trFmt === "function") return gm.trFmt(root.lang, zhText, enText, args)
        var out = root.zh ? zhText : enText
        if (args && args.length) {
            for (var i = 0; i < args.length; ++i) out = out.replace("%" + (i + 1), String(args[i]))
        }
        return out
    }
    readonly property color cardBg: dark ? "#2E333C" : "#FFFFFF"
    readonly property color fieldBg: dark ? "#1F2229" : "#F7F4EE"
    readonly property color chipBg: dark ? "#383E49" : "#F2EFE8"
    readonly property color lineCol: dark ? "#3E4552" : "#E6E0D5"
    readonly property color accentCol: dark ? "#C84B5D" : "#9E2A3B"
    readonly property color textPrimary: dark ? "#F5F6F8" : "#1C1917"
    readonly property color textSecondary: dark ? "#BAC2CF" : "#6B655D"

    opacity: visible ? 1.0 : 0.0
    Behavior on opacity { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }

    MouseArea {
        anchors.fill: parent
        onClicked: gm.showAboutModal = false
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 680)
        implicitHeight: aboutBox.implicitHeight + 44
        radius: 12
        clip: true
        color: root.cardBg
        border.width: 1
        border.color: root.lineCol
        scale: root.visible ? 1.0 : 0.96
        Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }

        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: aboutBox
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 22
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 14

                Rectangle {
                    Layout.preferredWidth: 68; Layout.preferredHeight: 68; Layout.alignment: Qt.AlignTop
                    radius: 12
                    color: "#FAF6EE"
                    border.width: 1; border.color: root.lineCol
                    Image {
                        anchors.fill: parent; anchors.margins: 6
                        source: "qrc:/GracefulMelody/app_logo.png"
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        text: "丝竹雅韵 · Graceful Melody"
                        font.family: root.uiFont; font.pixelSize: 20; font.bold: true
                        color: root.textPrimary
                    }
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: root.tr("苏晚颜软件工作室出品 · Wanyan Su  ·  灵感源自《燕云十六声》丝竹雅韵", "Produced by Wanyan Su Software Studio (Wanyan Su)  ·  Inspired by Where Winds Meet")
                        font.family: root.uiFont; font.pixelSize: 13
                        color: root.textSecondary
                    }
                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: "v" + gm.appVersion + (root.tr("  ·  交响乐团谱务与光学识谱工作站", "  ·  Orchestral Score & OMR Workstation"))
                        font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                        color: root.accentCol
                    }
                }

                Rectangle {
                    Layout.preferredWidth: 32; Layout.preferredHeight: 32; Layout.alignment: Qt.AlignTop
                    radius: 16
                    color: root.chipBg
                    Text { anchors.centerIn: parent; text: "✕"; font.pixelSize: 14; color: root.textPrimary }
                    MouseArea { objectName: "aboutX"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.showAboutModal = false }
                }
            }

            // GitHub Releases Updater Box
            Rectangle {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                implicitHeight: updBox.implicitHeight + 24
                radius: 8
                color: root.fieldBg
                border.width: 1; border.color: root.lineCol

                ColumnLayout {
                    id: updBox
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: root.tr("软件更新", "Software Updates")
                            font.family: root.uiFont; font.pixelSize: 14; font.bold: true
                            color: root.textPrimary
                        }

                        Rectangle {
                            Layout.preferredWidth: Math.max(64, chStableTxt.implicitWidth + 16); height: 28; radius: 5
                            opacity: root.canCheck ? 1 : 0.55
                            color: root.updateChannel === "stable" ? root.accentCol : root.chipBg
                            Text {
                                id: chStableTxt
                                anchors.centerIn: parent
                                text: root.tr("正式版", "Stable")
                                font.family: root.uiFont; font.pixelSize: 12
                                color: root.updateChannel === "stable" ? "#FFFFFF" : root.textPrimary
                            }
                            MouseArea {
                                objectName: "channel_stable"
                                anchors.fill: parent
                                enabled: root.canCheck
                                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: gm.checkForUpdates("stable")
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: Math.max(64, chBetaTxt.implicitWidth + 16); height: 28; radius: 5
                            opacity: root.canCheck ? 1 : 0.55
                            color: root.updateChannel === "beta" ? root.accentCol : root.chipBg
                            Text {
                                id: chBetaTxt
                                anchors.centerIn: parent
                                text: root.tr("测试版", "Beta")
                                font.family: root.uiFont; font.pixelSize: 12
                                color: root.updateChannel === "beta" ? "#FFFFFF" : root.textPrimary
                            }
                            MouseArea {
                                objectName: "channel_beta"
                                anchors.fill: parent
                                enabled: root.canCheck
                                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                onClicked: gm.checkForUpdates("beta")
                            }
                        }

                        Rectangle {
                            Layout.preferredWidth: Math.max(88, chkUpdTxt.implicitWidth + 18); height: 28; radius: 5
                            opacity: root.canCheck ? 1 : 0.55
                            color: root.chipBg; border.width: 1; border.color: root.accentCol
                            Text {
                                id: chkUpdTxt
                                anchors.centerIn: parent
                                text: gm.checkingUpdate ? "…" : (root.tr("检查更新", "Check"))
                                font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                                color: root.accentCol
                            }
                            MouseArea { objectName: "checkUpdate"; anchors.fill: parent; enabled: root.canCheck; cursorShape: Qt.PointingHandCursor; onClicked: gm.checkForUpdates(root.updateChannel) }
                        }
                    }

                    Text {
                        visible: gm.updateInfo.latestVersion !== undefined || gm.updateInfo.error !== undefined || gm.updateInfo.noReleaseInChannel === true
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        text: {
                            if (gm.updateInfo.error) {
                                return (root.tr("检查更新失败：", "Error: ")) + gm.updateInfo.error
                            }
                            if (gm.updateInfo.noReleaseInChannel === true) {
                                return root.updateChannel === "stable"
                                    ? root.tr("暂无正式版发布，可切换「测试版」获取公开测试更新", "No stable release yet — switch to Beta for preview updates")
                                    : root.tr("此频道暂无已发布的版本", "No releases published in this channel yet")
                            }
                            if (gm.updateInfo.localAhead)
                                return (root.tr("本机版本高于此频道最新版本 ", "Local version is newer than the latest release ")) + gm.updateInfo.latestVersion
                            if (gm.updateInfo.updateAvailable) {
                                var sz = gm.updateInfo.assetSize >= 52429 ? (" (" + (gm.updateInfo.assetSize / 1048576.0).toFixed(1) + " MB)") : ""
                                return (root.tr("发现新版本 ", "New version: ")) + gm.updateInfo.latestVersion + sz
                            }
                            return root.trFmt("当前已是最新版本 (v%1)", "Up to date (v%1)", [gm.appVersion])
                        }
                        font.family: root.uiFont; font.pixelSize: 13
                        color: gm.updateInfo.error
                               ? (root.dark ? "#FF8A80" : "#C42B1C")
                               : (gm.updateInfo.updateAvailable ? (root.dark ? "#6EE7AA" : "#156E42") : root.textSecondary)
                    }

                    // Live download / verify / launch / error feedback line
                    Text {
                        objectName: "updateStatus"
                        visible: gm.downloadProgress.state !== undefined && gm.downloadProgress.state !== "" && gm.downloadProgress.state !== "downloading"
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        text: {
                            var st = gm.downloadProgress.state || ""
                            if (st === "error") return (root.tr("更新未完成 · ", "Update failed · ")) + (gm.downloadProgress.error || "")
                            if (st === "deferred") {
                                var busy = gm.downloadProgress.reason === "busy"
                                return (busy ? (root.tr("保存乐谱并完成任务后，请手动运行已校验的安装包", "Save and finish pending jobs before running the verified installer"))
                                             : (root.tr("安装包已校验，未能启动。可手动打开", "Installer verified. Launch failed. Open manually")))
                                    + " " + gm.downloadProgress.path
                            }
                            if (st === "cancelled") return root.tr("已取消安装包下载", "Update download cancelled")
                            if (st === "launching") return root.tr("SHA-256 校验通过，正在启动安装程序…", "SHA-256 verified, launching installer…")
                            if (st === "verifying") return root.tr("正在校验安装包 SHA-256…", "Verifying installer SHA-256…")
                            return ""
                        }
                        font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                        color: gm.downloadProgress.state === "error"
                               ? (root.dark ? "#FF8A80" : "#C42B1C")
                               : (gm.downloadProgress.state === "launching" ? (root.dark ? "#6EE7AA" : "#156E42") : root.textSecondary)
                    }

                    RowLayout {
                        visible: gm.updateInfo.updateAvailable === true
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            visible: !gm.downloadingUpdate && gm.downloadProgress.state !== "launching"
                            implicitWidth: Math.max(120, dlUpdTxt.implicitWidth + 24); height: 32; radius: 6; color: root.accentCol
                            Text { id: dlUpdTxt; anchors.centerIn: parent; text: root.tr("下载并安装", "Download & Install"); font.family: root.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                            MouseArea { objectName: "downloadUpdate"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.startUpdateDownload() }
                        }

                        QQC.ProgressBar {
                            visible: gm.downloadingUpdate
                            Layout.fillWidth: true
                            Layout.minimumWidth: 70
                            from: 0; to: 100
                            value: gm.downloadProgress.percent ? gm.downloadProgress.percent : 0
                        }

                        Text {
                            visible: gm.downloadingUpdate
                            text: {
                                var pct = gm.downloadProgress.percent ? gm.downloadProgress.percent.toFixed(1) : "0"
                                var dl = gm.downloadProgress.downloadedMb ? gm.downloadProgress.downloadedMb.toFixed(1) : "0"
                                var tot = gm.downloadProgress.totalMb ? gm.downloadProgress.totalMb.toFixed(1) : "0"
                                var spd = gm.downloadProgress.speedMbps && gm.downloadProgress.speedMbps > 0.01
                                    ? (" · " + gm.downloadProgress.speedMbps.toFixed(1) + " MB/s")
                                    : ""
                                return pct + "% · " + dl + "/" + tot + " MB" + spd
                            }
                            font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary
                        }

                        Rectangle {
                            visible: gm.downloadingUpdate
                            implicitWidth: Math.max(58, cancelUpdTxt.implicitWidth + 16); height: 28; radius: 4
                            color: root.chipBg; border.width: 1; border.color: root.lineCol
                            Text { id: cancelUpdTxt; anchors.centerIn: parent; text: root.tr("取消", "Cancel"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                            MouseArea { objectName: "cancelUpdate"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.cancelUpdateDownload() }
                        }

                        Rectangle {
                            visible: gm.downloadProgress.state !== "launching" && Boolean(gm.updateInfo.assetUrl || gm.updateInfo.releaseUrl)
                            implicitWidth: Math.max(92, brDlTxt.implicitWidth + 18); height: gm.downloadingUpdate ? 28 : 32; radius: gm.downloadingUpdate ? 4 : 6
                            color: root.chipBg; border.width: 1; border.color: root.lineCol
                            Text { id: brDlTxt; anchors.centerIn: parent; text: root.tr("浏览器下载", "Browser Download"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                            MouseArea {
                                objectName: "openBrowserDownload"
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: gm.openExternalUrl(gm.updateInfo.assetUrl || gm.updateInfo.releaseUrl)
                            }
                        }

                        Item {
                            visible: !gm.downloadingUpdate
                            Layout.fillWidth: true
                        }
                    }
                }
            }

            // GPL-3.0 Attribution
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: root.tr("开源协议：GNU GPL v3.0。内置 MuseScore Studio 4.7.8 制谱核心，制谱、分谱排版与离线识谱均在本机完成；检查更新与云端识谱需联网。", "Licensed under GNU GPL v3.0, incorporating MuseScore Studio 4.7.8. Engraving, part layout, and offline OMR run locally; updates and cloud OMR require internet access.")
                font.family: root.uiFont; font.pixelSize: 13
                color: root.textSecondary
            }

            // Inline Diagnostics Export Confirmation Banner (visible inside modal!)
            Rectangle {
                visible: gm.lastDiagnosticsNotice.length > 0
                Layout.fillWidth: true
                implicitHeight: diagTxt.implicitHeight + 14
                radius: 6
                color: root.dark ? "#1E4A35" : "#E3F5EC"
                border.width: 1; border.color: root.dark ? "#358A60" : "#8ED3B0"
                Text {
                    id: diagTxt
                    anchors.fill: parent; anchors.margins: 7
                    text: gm.lastDiagnosticsNotice
                    font.family: root.uiFont; font.pixelSize: 12; font.bold: true
                    color: root.dark ? "#6EE7AA" : "#156E42"
                    wrapMode: Text.WordWrap
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle {
                    implicitWidth: Math.max(108, expSumTxt.implicitWidth + 20); height: 34; radius: 6
                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                    Text { id: expSumTxt; anchors.centerIn: parent; text: root.tr("导出诊断包", "Export Diagnostics"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                    MouseArea { objectName: "exportSummary"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.exportDiagnosticsBundle() }
                }
                Rectangle {
                    implicitWidth: Math.max(88, guideTxt.implicitWidth + 20); height: 34; radius: 6
                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                    Text { id: guideTxt; anchors.centerIn: parent; text: root.tr("快速引导", "Quick Guide"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                    MouseArea { objectName: "reopenOnboardingBtn"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.showOnboardingModal = true }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    implicitWidth: Math.max(108, siteTxt.implicitWidth + 20); height: 34; radius: 6
                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                    Text { id: siteTxt; anchors.centerIn: parent; text: root.tr("访问官方网站", "Official Website"); font.family: root.uiFont; font.pixelSize: 13; color: root.textPrimary }
                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.openExternalUrl("https://swy2018.github.io/graceful-melody-site/") }
                }
                Rectangle {
                    implicitWidth: Math.max(78, aboutCloseTxt.implicitWidth + 24); height: 34; radius: 6
                    color: root.accentCol
                    Text { id: aboutCloseTxt; anchors.centerIn: parent; text: root.tr("关闭", "Close"); font.family: root.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea { objectName: "aboutClose"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.showAboutModal = false }
                }
            }
        }
    }
}
