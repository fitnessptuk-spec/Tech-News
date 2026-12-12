import QtQuick
import qs.Commons
import qs.Ui

// Launcher for the Tech News GTK app. Left click opens the news, right click
// opens the AI settings (agent selection). Starts no timers or processes
// until clicked.
BarWidget {
  id: root
  moduleName: "snax2.tech-news"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property string launcher: "\"$HOME/.local/bin/tech-news\""

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F0395}"
    tooltipText: strings.t("tooltip")
    onPressed: function(mouseButton) {
      if (!root.bar) return
      if (mouseButton === Qt.RightButton) root.bar.run(root.launcher + " --settings")
      else root.bar.run(root.launcher)
    }
  }
}
