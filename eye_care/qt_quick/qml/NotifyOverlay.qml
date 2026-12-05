import QtQuick
import QtQuick.Window

// 休息提醒浮层。Windows Acrylic 随整个窗口淡入淡出。
Window {
    id: win
    width: 400
    height: 160
    flags: Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
           | (automaticRest ? Qt.WindowDoesNotAcceptFocus : 0)
    color: "transparent"
    visible: false
    opacity: cardVisible ? 1.0 : 0.0
    Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutQuad } }

    // ---- 与 Python 的契约 ----
    property string messageText: "连续使用时间已达到提醒阈值，建议休息。"
    property bool cardVisible: false
    property bool acrylicAvailable: false
    property bool automaticRest: false
    readonly property size countdownSize: Qt.size(368, 80)
    readonly property real countdownRadius: 18
    property int countdownSeconds: 0
    property real countdownProgress: 1.0
    readonly property bool skipPressed: automaticRest && skipMouse.pressed
    readonly property real presentationOpacity: Math.min(opacity, automaticRest ? countdownCard.opacity : card.opacity)
    signal actionTriggered(string name)

    Item {
        id: countdownCard
        visible: win.automaticRest
        anchors.centerIn: parent
        width: win.countdownSize.width
        height: win.countdownSize.height
        scale: Math.min(1, win.width / width, win.height / height)
        opacity: win.cardVisible ? 1.0 : 0.0
        Behavior on opacity { NumberAnimation { duration: 170; easing.type: Easing.OutQuad } }

        Rectangle {
            anchors.fill: parent
            radius: win.countdownRadius
            color: win.acrylicAvailable ? "#66080E1C" : "#F211151E"
            Rectangle {
                anchors.fill: parent
                radius: parent.radius
                color: "transparent"
                border.color: "#1AFFFFFF"
                border.width: 1
            }
        }

        Text {
            id: countdownText
            anchors.verticalCenter: skipButton.verticalCenter
            width: 75
            x: (countdownTitle.x + countdownTitle.width + skipButton.x - width) / 2
            text: String(Math.floor(win.countdownSeconds / 60)).padStart(2, "0")
                  + ":" + String(win.countdownSeconds % 60).padStart(2, "0")
            horizontalAlignment: Text.AlignHCenter
            color: "#EBFFFFFF"
            font.pixelSize: 25
            font.bold: true
            font.features: { "tnum": 1 }
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 14
        }

        Text {
            id: countdownTitle
            anchors.left: parent.left
            anchors.leftMargin: 20
            anchors.verticalCenter: skipButton.verticalCenter
            width: Math.min(implicitWidth, skipButton.x - x - countdownText.width - 20)
            text: "即将自动休息"
            color: "#A6FFFFFF"
            font.pixelSize: 17
            font.bold: true
            elide: Text.ElideRight
        }

        Rectangle {
            id: skipButton
            anchors.right: parent.right
            anchors.rightMargin: 18
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: -5
            width: skipText.implicitWidth + 36
            height: 34
            radius: 12
            Accessible.role: Accessible.Button
            Accessible.name: skipText.text
            color: skipMouse.containsMouse ? "#3A8AE0" : "#2D7DD2"

            Text {
                id: skipText
                anchors.centerIn: parent
                text: "跳过本轮"
                color: "#FFFFFF"
                font.pixelSize: 14
                font.bold: true
            }

            MouseArea {
                id: skipMouse
                anchors.fill: parent
                enabled: win.cardVisible
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: win.actionTriggered("snooze")
            }
        }

        Rectangle {
            anchors.left: countdownTitle.left
            anchors.right: skipButton.right
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 13
            height: 3
            radius: height / 2
            color: "#25FFFFFF"
            Rectangle {
                visible: width > 0
                width: parent.width * win.countdownProgress
                height: parent.height
                radius: height / 2
                color: "#A3BCDC"
            }
        }
    }

    Rectangle {
        id: card
        visible: !win.automaticRest
        anchors.fill: parent
        color: win.acrylicAvailable ? "#26101826" : "#E6101826"
        opacity: win.cardVisible ? 1.0 : 0.0
        Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutQuad } }

        // 轻微内描边
        Rectangle {
            anchors.fill: parent
            color: "transparent"
            border.color: "#14FFFFFF"
            border.width: 1
        }

        Column {
            anchors.fill: parent

            // 标题栏
            Item {
                width: parent.width
                height: 44

                Row {
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.left: parent.left
                    anchors.leftMargin: 12
                    spacing: 8
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        color: "#3b82f6"
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    Text {
                        text: "休息提醒"
                        color: "#ffffff"
                        font.pixelSize: 13
                        font.bold: true
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }

                Rectangle {
                    id: closeBtn
                    width: 32; height: 32; radius: 10
                    anchors.right: parent.right
                    anchors.rightMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    color: closeMa.containsMouse ? "#1FFFFFFF" : "#0FFFFFFF"
                    border.color: "#1AFFFFFF"
                    border.width: 1
                    Text { anchors.centerIn: parent; text: "✕"; color: "#E6FFFFFF"; font.pixelSize: 13 }
                    MouseArea {
                        id: closeMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: win.actionTriggered("dismiss")
                    }
                }

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: "#14FFFFFF"
                }
            }

            // 正文
            Item {
                width: parent.width
                height: parent.height - 44

                Text {
                    id: msg
                    text: win.messageText
                    color: "#F2E5E7EB"
                    font.pixelSize: 13
                    lineHeight: 1.45
                    wrapMode: Text.WordWrap
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.leftMargin: 14
                    anchors.rightMargin: 14
                    anchors.topMargin: 14
                }

                Row {
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.rightMargin: 14
                    anchors.bottomMargin: 12
                    spacing: 10

                    // 跳过本轮
                    Rectangle {
                        width: laterTxt.implicitWidth + 32
                        height: 34
                        radius: 12
                        color: laterMa.containsMouse ? "#14FFFFFF" : "#12FFFFFF"
                        border.color: "#1FFFFFFF"
                        border.width: 1
                        Text { id: laterTxt; anchors.centerIn: parent; text: "跳过本轮"; color: "#E5E7EB"; font.pixelSize: 13 }
                        MouseArea {
                            id: laterMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: win.actionTriggered("snooze")
                        }
                    }

                    // 立刻休息
                    Rectangle {
                        width: nowTxt.implicitWidth + 32
                        height: 34
                        radius: 12
                        color: nowMa.containsMouse ? "#E63b82f6" : "#C73b82f6"
                        border.color: "#D13b82f6"
                        border.width: 1
                        Text { id: nowTxt; anchors.centerIn: parent; text: "立刻休息"; color: "#ffffff"; font.pixelSize: 13 }
                        MouseArea {
                            id: nowMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: win.actionTriggered("rest")
                        }
                    }
                }
            }
        }
    }
}
