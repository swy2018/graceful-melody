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
    id: mode3Root
    required property var studio
    property alias jpEdit: jpEdit

    contentWidth: width
    contentHeight: jpCol.implicitHeight + 24
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    QQC.ScrollBar.vertical: QQC.ScrollBar { policy: QQC.ScrollBar.AsNeeded }

    ColumnLayout {
        id: jpCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12; spacing: 10

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: jpIn.implicitHeight + 24
            radius: 8; color: mode3Root.studio.cardBg; border.width: 1; border.color: mode3Root.studio.lineCol

            ColumnLayout {
                id: jpIn
                anchors.fill: parent; anchors.margins: 12; spacing: 10

                // Multi-part selector when full score has >1 part!
                ColumnLayout {
                    visible: mode3Root.studio.controller.partsList.length > 1
                    Layout.fillWidth: true; spacing: 5
                    Text { text: mode3Root.studio.tr("选择要转简谱的声部：", "Part to convert:"); font.family: mode3Root.studio.uiFont; font.pixelSize: 12; font.bold: true; color: mode3Root.studio.textSecondary }
                    Flow {
                        visible: mode3Root.studio.controller.partsList.length <= 6
                        Layout.fillWidth: true; spacing: 5
                        Repeater {
                            model: mode3Root.studio.controller.partsList
                            delegate: Rectangle {
                                id: jpPt
                                required property int index
                                required property var modelData
                                readonly property bool act: mode3Root.studio.selectedJianpuPartIndex === index
                                implicitWidth: Math.min(130, jpPtLbl.implicitWidth + 14); height: 26; radius: 5
                                color: act ? mode3Root.studio.accentCol : (jpPtMa.containsMouse ? mode3Root.studio.chipHover : mode3Root.studio.chipBg)
                                border.width: 1; border.color: act ? mode3Root.studio.accentCol : mode3Root.studio.lineCol
                                Text { id: jpPtLbl; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: jpPt.modelData.name; font.family: mode3Root.studio.uiFont; font.pixelSize: 12; font.bold: jpPt.act; color: jpPt.act ? "#FFFFFF" : mode3Root.studio.textPrimary }
                                MouseArea { id: jpPtMa; objectName: "jpPart_" + jpPt.index; enabled: !mode3Root.studio.controller.sidecarBusy; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode3Root.studio.selectedJianpuPartIndex = jpPt.index }
                            }
                        }
                    }
                    GracefulMelodyStudioPartCombo {
            studio: mode3Root.studio
                        objectName: "partCombo_jianpu"
                        visible: mode3Root.studio.controller.partsList.length > 6
                        Accessible.name: mode3Root.studio.tr("选择要转简谱的声部", "Select part to convert to Jianpu")
                        model: mode3Root.studio.allPartComboLabels("")
                        targetIndex: Math.max(0, mode3Root.studio.selectedJianpuPartIndex)
                        onActivated: function(idx) { mode3Root.studio.selectedJianpuPartIndex = idx }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(34, jpMovTxt.implicitHeight + 10); radius: 6; clip: true
                        opacity: mode3Root.studio.controller.hasScore && !mode3Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: jpMovMa.containsMouse ? mode3Root.studio.accentHover : mode3Root.studio.accentCol
                        Text { id: jpMovTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode3Root.studio.tr("生成首调简谱", "Movable-Do"); font.family: mode3Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                        MouseArea { id: jpMovMa; objectName: "convertJianpu"; anchors.fill: parent; hoverEnabled: true; enabled: mode3Root.studio.controller.hasScore && !mode3Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode3Root.studio.generateJianpu("movable") }
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true; implicitHeight: Math.max(34, jpFixTxt.implicitHeight + 10); radius: 6; clip: true
                        opacity: mode3Root.studio.controller.hasScore && !mode3Root.studio.controller.sidecarBusy ? 1.0 : 0.45
                        color: jpFixMa.containsMouse ? mode3Root.studio.chipHover : mode3Root.studio.chipBg; border.width: 1; border.color: mode3Root.studio.lineCol
                        Text { id: jpFixTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 6; anchors.rightMargin: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode3Root.studio.tr("生成固定调简谱", "Fixed-Do"); font.family: mode3Root.studio.uiFont; font.pixelSize: 13; color: mode3Root.studio.textPrimary }
                        MouseArea { id: jpFixMa; objectName: "jpFixMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode3Root.studio.controller.hasScore && !mode3Root.studio.controller.sidecarBusy; cursorShape: Qt.PointingHandCursor; onClicked: mode3Root.studio.generateJianpu("fixed") }
                    }
                }

                // Click-to-zoom Jianpu engraved preview box
                Rectangle {
                    visible: mode3Root.studio.matchingJianpu && mode3Root.studio.controller.jianpuPreviewPath.length > 0
                    Layout.fillWidth: true; Layout.preferredHeight: 280
                    radius: 6; color: "#FFFFFF"; border.width: 1; border.color: mode3Root.studio.lineCol
                    clip: true

                    Image {
                        anchors.fill: parent; anchors.margins: 6
                        source: mode3Root.studio.controller.jianpuPreviewPath
                        fillMode: Image.PreserveAspectFit; smooth: true
                    }
                    Rectangle {
                        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 6
                        implicitWidth: zBadge.implicitWidth + 12; height: 22; radius: 4
                        color: "#D020242B"
                        Text { id: zBadge; anchors.centerIn: parent; text: mode3Root.studio.tr("🔍 点击放大查看", "🔍 Click to enlarge"); font.family: mode3Root.studio.uiFont; font.pixelSize: 11; color: "#FFFFFF" }
                    }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        objectName: "showJp"; onClicked: { mode3Root.studio.jianpuLightboxZoom = 1.0; mode3Root.studio.showJianpuLightbox = true }
                    }
                }

                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: mode3Root.studio.tr("简谱草稿（仅主声部，可转回五线谱）", "Jianpu draft (primary voice only)"); font.family: mode3Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: mode3Root.studio.textPrimary }
                Text {
                    visible: mode3Root.studio.generatedText && !mode3Root.studio.matchingJianpu
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: mode3Root.studio.warnText
                    font.family: mode3Root.studio.uiFont; font.pixelSize: 12
                    text: mode3Root.studio.tr("声部已切换，请为当前声部重新生成简谱。", "Part changed. Generate a new draft for this part.")
                }
                QQC.ScrollView {
                    Layout.fillWidth: true; Layout.preferredHeight: 160
                    clip: true
                    QQC.TextArea {
                        id: jpEdit
                        objectName: "jpEdit"
                        readOnly: mode3Root.studio.controller.sidecarBusy
                        text: mode3Root.studio.sampleJianpu
                        font.family: mode3Root.studio.uiFont; font.pixelSize: 13; color: mode3Root.studio.textPrimary
                        wrapMode: TextEdit.Wrap
                        background: Rectangle { color: mode3Root.studio.fieldBg; radius: 6; border.width: 1; border.color: jpEdit.activeFocus ? mode3Root.studio.accentCol : mode3Root.studio.lineCol }
                        Keys.onEscapePressed: mode3Root.studio.releaseEditorFocus()
                    }
                }

                Rectangle {
                    visible: mode3Root.studio.matchingJianpu && mode3Root.studio.controller.lastJianpuPdfPath.length > 0 && !mode3Root.studio.controller.sidecarBusy
                    Layout.fillWidth: true; implicitHeight: Math.max(36, jpPdfTxt.implicitHeight + 12); radius: 6; clip: true
                    color: jpPdfMa.containsMouse ? "#2E7D54" : "#246644"
                    Text { id: jpPdfTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode3Root.studio.tr("导出简谱矢量 PDF", "Export Jianpu PDF"); font.family: mode3Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea { id: jpPdfMa; objectName: "jpPdfMa"; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: mode3Root.studio.controller.exportJianpuPdf() }
                }

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: Math.max(36, jpToTxt.implicitHeight + 12); radius: 6; clip: true
                    opacity: mode3Root.studio.canLoadJianpu ? 1.0 : 0.45
                    color: jpToMa.containsMouse ? mode3Root.studio.accentHover : mode3Root.studio.accentCol
                    Text { id: jpToTxt; anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; anchors.leftMargin: 8; anchors.rightMargin: 8; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; text: mode3Root.studio.tr("转为五线谱并打开", "Convert to Staff"); font.family: mode3Root.studio.uiFont; font.pixelSize: 13; font.bold: true; color: "#FFFFFF" }
                    MouseArea {
                        id: jpToMa; objectName: "jpToMa"; anchors.fill: parent; hoverEnabled: true; enabled: mode3Root.studio.canLoadJianpu; cursorShape: Qt.PointingHandCursor
                        onClicked: { mode3Root.studio.controller.runJianpuToScore(jpEdit.text, mode3Root.studio.generatedJianpuPart >= 0 ? mode3Root.studio.controller.scoreTitle : "Jianpu Conversion", mode3Root.studio.selectedJianpuPartIndex); mode3Root.studio.releaseEditorFocus() }
                    }
                }
            }
        }
    }
}
