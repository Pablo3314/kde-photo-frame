// Widget de Plasma «Marco de Fotos».
// Muestra el mismo marco que la ventana a pantalla completa (FrameView.qml).
// Todo se configura desde el diálogo de configuración del widget (pestañas
// Fotos, Aspecto, Clima y General), que habla con el servicio local.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    Plasmoid.title: i18n("Marco de Fotos")
    Plasmoid.icon: "image-x-generic"
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    Plasmoid.constraintHints: Plasmoid.CanFillArea
    toolTipMainText: i18n("Marco de Fotos")
    toolTipSubText: i18n("Fotos de Google Fotos con reloj, fecha y clima")

    readonly property string backendUrl: root.normalizeUrl(plasmoid.configuration.backendUrl)
    // En edición de Plasma (mover/redimensionar) el marco se pausa para no gastar CPU.
    readonly property bool frameActive: root.visible && !Plasmoid.userConfiguring

    preferredRepresentation: fullRepresentation

    function normalizeUrl(value) {
        var u = String(value || "").trim();
        if (u === "") return "http://127.0.0.1:8765";
        if (!/^https?:\/\//i.test(u)) u = "http://" + u;
        return u.replace(/\/+$/, "");
    }

    // Pide al servicio local que abra el marco en su propia ventana a pantalla completa.
    function openFullscreenWindow() {
        var xhr = new XMLHttpRequest();
        xhr.open("POST", root.backendUrl + "/api/frame/open");
        xhr.setRequestHeader("Content-Type", "application/json");
        xhr.timeout = 15000;
        xhr.onreadystatechange = function() {
            if (xhr.readyState !== XMLHttpRequest.DONE) return;
            if (xhr.status < 200 || xhr.status >= 300) {
                console.warn("Marco de Fotos: no se pudo abrir la pantalla completa (HTTP " + xhr.status + ")");
            }
        };
        try { xhr.send(JSON.stringify({ fullscreen: true })); }
        catch (e) { console.warn("Marco de Fotos: no se pudo contactar con el servicio local"); }
    }

    // En el panel: icono compacto que abre el marco en una ventana emergente.
    // Un doble clic abre directamente la ventana a pantalla completa.
    compactRepresentation: MouseArea {
        id: compactArea
        Layout.minimumWidth: Kirigami.Units.iconSizes.smallMedium
        Layout.minimumHeight: Kirigami.Units.iconSizes.smallMedium
        hoverEnabled: true
        onClicked: root.expanded = !root.expanded
        onDoubleClicked: {
            root.expanded = false;
            root.openFullscreenWindow();
        }

        Kirigami.Icon {
            anchors.fill: parent
            source: "image-x-generic"
            active: compactArea.containsMouse
        }
    }

    // En el escritorio (o en la ventana emergente del panel): el marco completo.
    fullRepresentation: Item {
        id: fullRep
        Layout.minimumWidth: Kirigami.Units.gridUnit * 16
        Layout.minimumHeight: Kirigami.Units.gridUnit * 10
        Layout.preferredWidth: Kirigami.Units.gridUnit * 40
        Layout.preferredHeight: Kirigami.Units.gridUnit * 22

        FrameView {
            id: frame
            anchors.fill: parent
            backendUrl: root.backendUrl
            active: root.frameActive
            hostWindow: false
            accentColor: Kirigami.Theme.highlightColor
        }
    }
}
