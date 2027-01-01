/*
 * SPDX-License-Identifier: GPL-3.0-only
 * 丝竹雅韵 (Graceful Melody) — Modular Extension & SoundFont Center
 * Built-in open-source OMR: HOMR ONNX; flagship commercial OMR connects via GracefulOMR Pro API in Mode 1.
 * Optional offline download pack:
 *   1. Orchestral Enhanced SoundFont (FluidR3Mono GM SF3)
 */

pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts

import MuseScore.AppShell

Rectangle {
    id: root

    visible: gm.showExtensionsModal
    focus: visible
    color: Qt.rgba(0, 0, 0, 0.50)

    onVisibleChanged: {
        if (visible) forceActiveFocus()
        else removeDialog.close()
    }

    Keys.onEscapePressed: {
        if (!gm.downloadingExtension) gm.showExtensionsModal = false
    }

    QQC.Dialog {
        id: removeDialog
        anchors.centerIn: parent
        width: Math.min(root.width - 48, 490)
        modal: true
        focus: true
        property string packId
        property string packName
        property string target
        title: root.tr("确认卸载扩展", "Uninstall extension?")
        contentItem: ColumnLayout {
            spacing: 12
            QQC.Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: (root.tr("将移除 ", "Remove ")) + removeDialog.packName
                    + (root.tr("。重新使用需要再次安装。", ". Reinstall to use it again."))
            }
            QQC.Label {
                objectName: "removeTarget"
                Layout.fillWidth: true
                wrapMode: Text.WrapAnywhere
                textFormat: Text.PlainText
                text: removeDialog.target
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                QQC.Button {
                    objectName: "cancelRemove"
                    text: root.tr("取消", "Cancel")
                    onClicked: removeDialog.reject()
                }
                QQC.Button {
                    text: root.tr("卸载", "Uninstall")
                    enabled: !gm.downloadingExtension && !gm.sidecarBusy
                    onClicked: removeDialog.accept()
                }
            }
        }
        onAccepted: gm.uninstallExtensionPack(packId)
    }

    GracefulMelodyController {
        id: gm
        Component.onCompleted: gm.init()
    }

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
    readonly property color accentHover: dark ? "#B53B4C" : "#872231"
    readonly property color textPrimary: dark ? "#F5F6F8" : "#1C1917"
    readonly property color textSecondary: dark ? "#BAC2CF" : "#6B655D"

    opacity: visible ? 1.0 : 0.0
    Behavior on opacity { NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }

    MouseArea {
        anchors.fill: parent
        onClicked: if (!gm.downloadingExtension) gm.showExtensionsModal = false
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 80, 720)
        implicitHeight: Math.min(parent.height - 60, extCol.implicitHeight + 44)
        radius: 12
        color: root.cardBg
        border.width: 1
        border.color: root.lineCol
        scale: root.visible ? 1.0 : 0.96
        Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }

        MouseArea { anchors.fill: parent }

        ColumnLayout {
            id: extCol
            anchors.fill: parent
            anchors.margins: 22
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: root.tr("音色库与扩展中心", "SoundFonts & Extensions")
                        font.family: root.uiFont; font.pixelSize: 18; font.bold: true
                        color: root.textPrimary
                    }
                    Text {
                        text: root.tr("制谱核心、乐理校验与离线基础识谱已内置；GracefulOMR Pro 激活码可在「进谱与识谱」栏输入。", "Engraving, theory validation, and offline basic OMR are built in. Activate GracefulOMR Pro in Score Intake.")
                        font.family: root.uiFont; font.pixelSize: 12
                        color: root.textSecondary
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }

                Rectangle {
                    implicitWidth: 32; height: 32; radius: 16
                    opacity: gm.downloadingExtension ? 0.45 : 1.0
                    color: root.chipBg
                    Text { anchors.centerIn: parent; text: "✕"; font.pixelSize: 14; color: root.textPrimary }
                    MouseArea { objectName: "extensionsX"; anchors.fill: parent; enabled: !gm.downloadingExtension; cursorShape: Qt.PointingHandCursor; onClicked: gm.showExtensionsModal = false }
                }
            }

            // Global Extension Status / Error Banner
            Rectangle {
                visible: gm.extensionProgress.state !== undefined && gm.extensionProgress.state !== ""
                Layout.fillWidth: true
                implicitHeight: stCol.implicitHeight + 16
                radius: 8
                color: root.fieldBg
                border.width: 1
                border.color: gm.extensionProgress.state === "error" ? "#C42B1C" : root.lineCol

                ColumnLayout {
                    id: stCol
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text {
                            Layout.fillWidth: true
                            text: {
                                var st = gm.extensionProgress.state || ""
                                if (st === "error") return (root.tr("安装失败：", "Error: ")) + (gm.extensionProgress.error || "")
                                if (st === "downloading") {
                                    var pct = gm.extensionProgress.percent ? gm.extensionProgress.percent.toFixed(1) : "0"
                                    var dl = gm.extensionProgress.downloadedMb ? gm.extensionProgress.downloadedMb.toFixed(1) : "0"
                                    var tot = gm.extensionProgress.totalMb ? gm.extensionProgress.totalMb.toFixed(1) : "0"
                                    var spd = gm.extensionProgress.speedMbps ? gm.extensionProgress.speedMbps.toFixed(1) : "0"
                                    return (root.tr("正在下载扩展包：", "Downloading: ")) + pct + "% (" + dl + " / " + tot + " MB · " + spd + " MB/s)"
                                }
                                return gm.extensionProgress.message || st
                            }
                            font.family: root.uiFont; font.pixelSize: 13; font.bold: true
                            color: gm.extensionProgress.state === "error"
                                   ? (root.dark ? "#FF8A80" : "#C42B1C")
                                   : (gm.extensionProgress.state === "installed" ? (root.dark ? "#6EE7AA" : "#156E42") : root.textPrimary)
                            wrapMode: Text.WordWrap
                        }
                        Rectangle {
                            visible: gm.downloadingExtension && gm.extensionProgress.state !== "extracting"
                            implicitWidth: Math.max(64, extCancelTxt.implicitWidth + 16); height: 26; radius: 5
                            color: root.chipBg; border.width: 1; border.color: root.lineCol
                            Text { id: extCancelTxt; anchors.centerIn: parent; text: root.tr("取消", "Cancel"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                            MouseArea { objectName: "extCancel"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.cancelExtensionDownload() }
                        }
                    }

                    QQC.ProgressBar {
                        visible: gm.downloadingExtension
                        Layout.fillWidth: true
                        from: 0; to: 100
                        value: gm.extensionProgress.percent ? gm.extensionProgress.percent : 0
                    }
                }
            }

            // Extension Cards
            Repeater {
                model: gm.extensionPacks

                delegate: Rectangle {
                    id: pkCard
                    required property var modelData
                    readonly property bool isInst: modelData.installed === true
                    readonly property bool isBusyThis: gm.downloadingExtension && gm.activeExtensionId === modelData.id

                    Layout.fillWidth: true
                    implicitHeight: pkIn.implicitHeight + 22
                    radius: 8
                    color: root.fieldBg
                    border.width: 1
                    border.color: isInst ? (root.dark ? "#358A60" : "#8ED3B0") : root.lineCol

                    RowLayout {
                        id: pkIn
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 14

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                    text: root.tr(pkCard.modelData.nameZh, pkCard.modelData.nameEn)
                                    font.family: root.uiFont; font.pixelSize: 14; font.bold: true
                                    color: root.textPrimary
                                }
                                Rectangle {
                                    implicitWidth: szLbl.implicitWidth + 12; height: 20; radius: 10
                                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                                    Text { id: szLbl; anchors.centerIn: parent; text: pkCard.modelData.sizeLabel; font.family: root.uiFont; font.pixelSize: 11; color: root.textSecondary }
                                }
                                Rectangle {
                                    visible: pkCard.isInst
                                    implicitWidth: okLbl.implicitWidth + 12; height: 20; radius: 10
                                    color: root.dark ? "#1E4A35" : "#E3F5EC"
                                    border.width: 1; border.color: root.dark ? "#358A60" : "#8ED3B0"
                                    Text {
                                        id: okLbl; anchors.centerIn: parent
                                        text: pkCard.modelData.bundled === true
                                              ? root.tr("✓ 已内置", "✓ Built-in")
                                              : root.tr("✓ 已就绪", "✓ Ready")
                                        font.family: root.uiFont; font.pixelSize: 11; font.bold: true
                                        color: root.dark ? "#6EE7AA" : "#156E42"
                                    }
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                text: root.tr(pkCard.modelData.descZh, pkCard.modelData.descEn)
                                font.family: root.uiFont; font.pixelSize: 12
                                color: root.textSecondary
                            }
                        }

                        ColumnLayout {
                            spacing: 6
                            Layout.alignment: Qt.AlignVCenter

                            Rectangle {
                                visible: !pkCard.isInst
                                implicitWidth: Math.max(106, insBtnTxt.implicitWidth + 20); height: 34; radius: 6
                                opacity: gm.downloadingExtension ? 0.55 : 1.0
                                color: insMa.containsMouse && !gm.downloadingExtension ? root.accentHover : root.accentCol
                                Text {
                                    id: insBtnTxt
                                    anchors.centerIn: parent
                                    text: pkCard.isBusyThis ? (root.tr("下载中…", "Installing…")) : (root.tr("一键下载安装", "Install"))
                                    font.family: root.uiFont; font.pixelSize: 12; font.bold: true; color: "#FFFFFF"
                                }
                                MouseArea {
                                    id: insMa; objectName: "install_" + pkCard.modelData.id; anchors.fill: parent; hoverEnabled: true; enabled: !gm.downloadingExtension && !gm.sidecarBusy
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: gm.installExtensionPack(pkCard.modelData.id)
                                }
                            }

                            Rectangle {
                                visible: pkCard.isInst && pkCard.modelData.canUninstall === true
                                implicitWidth: Math.max(88, uninsBtnTxt.implicitWidth + 18); height: 30; radius: 6
                                color: root.chipBg; border.width: 1; border.color: root.lineCol
                                Text { id: uninsBtnTxt; anchors.centerIn: parent; text: root.tr("卸载释放", "Uninstall"); font.family: root.uiFont; font.pixelSize: 12; color: root.textPrimary }
                                MouseArea {
                                    anchors.fill: parent; enabled: !gm.downloadingExtension && !gm.sidecarBusy; cursorShape: Qt.PointingHandCursor
                                    objectName: "uninstall_" + pkCard.modelData.id
                                    onClicked: {
                                        removeDialog.packId = pkCard.modelData.id
                                        removeDialog.packName = root.tr(pkCard.modelData.nameZh, pkCard.modelData.nameEn)
                                        removeDialog.target = pkCard.modelData.installDir
                                            + (pkCard.modelData.id === "orchestral_soundfont" ? "/FluidR3Mono_GM.sf3" : "")
                                        if (Qt.platform.os === "windows")
                                            removeDialog.target = removeDialog.target.replace(/\//g, "\\")
                                        removeDialog.open()
                                    }
                                }
                            }
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle {
                    implicitWidth: Math.max(104, refExtTxt.implicitWidth + 20); height: 32; radius: 6
                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                    Text { id: refExtTxt; anchors.centerIn: parent; text: root.tr("刷新状态", "Refresh"); font.family: root.uiFont; font.pixelSize: 13; color: root.textPrimary }
                    MouseArea { objectName: "refreshExtensions"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.refreshExtensionPacks() }
                }
                Rectangle {
                    implicitWidth: Math.max(128, sfDirTxt.implicitWidth + 20); height: 32; radius: 6
                    color: root.chipBg; border.width: 1; border.color: root.lineCol
                    Text { id: sfDirTxt; anchors.centerIn: parent; text: root.tr("打开音色库目录", "SoundFonts Folder"); font.family: root.uiFont; font.pixelSize: 13; color: root.textPrimary }
                    MouseArea { objectName: "openSoundFontsFolderBtn"; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: gm.openSoundFontsFolder() }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    implicitWidth: Math.max(78, extCloseTxt.implicitWidth + 24); height: 32; radius: 6
                    opacity: gm.downloadingExtension ? 0.45 : 1.0
                    color: root.accentCol
                    Text { id: extCloseTxt; anchors.centerIn: parent; text: root.tr("关闭", "Close"); font.family: root.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea { objectName: "extensionsClose"; anchors.fill: parent; enabled: !gm.downloadingExtension; cursorShape: Qt.PointingHandCursor; onClicked: gm.showExtensionsModal = false }
                }
            }
        }
    }
}
