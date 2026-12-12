import QtQuick
import qs.Commons
import qs.Ui

// Launcher for the Tech News GTK app. Left click opens the news, right click
// opens the AI settings (agent selection). Starts no timers or processes
// until clicked.
//
// Bar orientation: on a horizontal (top/bottom) bar the widget is as tall as
// the bar and as wide as its icon slot; on a vertical (left/right) bar it is
// as wide as the bar and as tall as its icon slot. The icon never changes
// size, so the widget never grows and `fixedEdge` needs no special handling.
BarWidget {
  id: root
  moduleName: "snax2.tech-news"

  implicitWidth: root.vertical ? root.barSize : button.implicitWidth
  implicitHeight: root.vertical ? button.implicitHeight : root.barSize

  readonly property string launcher: "\"$HOME/.local/bin/tech-news\""

  // A third-party widget's `bar` is always the shell's PluginBarApi facade;
  // the typed reference gives qmllint (and us) its real members.
  readonly property PluginBarApi barApi: root.bar as PluginBarApi

  Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F0395}"
    tooltipText: strings.t("tooltip")
    onPressed: function(mouseButton) {
      if (!root.barApi) return
      if (mouseButton === Qt.RightButton) root.barApi.run(root.launcher + " --settings")
      else root.barApi.run(root.launcher)
    }
  }
}
