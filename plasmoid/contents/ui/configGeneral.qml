// Configuración general del widget: dirección del servicio local,
// sincronización, caché, estado y atajos. El resto de ajustes están en las
// pestañas Fotos, Aspecto y Clima de esta misma ventana.
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM
import "configApi.js" as Api

KCM.SimpleKCM {
    id: page

    property alias cfg_backendUrl: backendField.text

    readonly property string effectiveUrl: page.normalizeUrl(backendField.text)
    readonly property int contentMaxWidth: Kirigami.Units.gridUnit * 46
    readonly property color subtleColor: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.14)
    readonly property color cardColor: Kirigami.Theme.alternateBackgroundColor

    property string probeStatus: ""
    property bool probeOk: false
    property bool probeBusy: false

    property bool loading: true
    property bool loaded: false
    property string loadError: ""
    property bool saving: false
    property string savedText: ""
    property string saveError: ""

    function normalizeUrl(value) {
        return Api.normalizeUrl(value);
    }

    // ------------------------------------------------------------- servicio
    function probe() {
        page.probeBusy = true;
        page.probeStatus = i18n("Comprobando…");
        Api.get(page.effectiveUrl, "/api/state", function(ok, status, data, detail) {
            page.probeBusy = false;
            if (ok && data) {
                page.probeOk = true;
                var n = Number(data.photos) || 0;
                var albums = (data.albums && data.albums.length) ? data.albums.length : 0;
                var web = Number(data.web_photos) || 0;
                var picker = Number(data.picker_photos) || 0;
                if (n > 0) {
                    page.probeStatus = i18n("Servicio conectado: %1 · %2 compartidos · %3 modo web · %4 Picker.",
                                            i18np("%1 foto", "%1 fotos", n),
                                            i18np("%1 álbum", "%1 álbumes", albums),
                                            i18np("%1 foto", "%1 fotos", web),
                                            i18np("%1 foto", "%1 fotos", picker));
                } else {
                    page.probeStatus = i18n("Servicio conectado, pero todavía no hay fotos. Añádelas en la pestaña Fotos.");
                }
            } else {
                page.probeOk = false;
                page.probeStatus = i18n("No se pudo conectar con el servicio (%1).", detail || "error");
            }
        });
    }

    function openSettings() {
        Qt.openUrlExternally(page.effectiveUrl + "/");
    }

    function openFullscreen() {
        page.probeBusy = true;
        Api.post(page.effectiveUrl, "/api/frame/open", { fullscreen: true }, function(ok, status, data, detail) {
            page.probeBusy = false;
            if (ok) {
                page.probeOk = true;
                page.probeStatus = i18n("Pantalla completa abierta.");
            } else {
                page.probeOk = false;
                page.probeStatus = i18n("No se pudo abrir la pantalla completa: %1", detail || "error");
            }
        });
    }

    // --------------------------------------------------- sincronización / caché
    Timer {
        id: saveTimer
        interval: 450
        repeat: false
        onTriggered: page.saveSettings()
    }

    function loadSettings() {
        Api.get(page.effectiveUrl, "/api/config", function(ok, status, data, detail) {
            if (!ok || !data) {
                page.loadError = detail || i18n("No se pudo leer la configuración del servicio local.");
                page.loading = false;
                return;
            }
            page.loading = true;
            syncSpin.value = Number(data.sync && data.sync.interval_minutes) || 360;
            cacheSpin.value = Number(data.cache && data.cache.max_mb) || 1024;
            page.loading = false;
            page.loaded = true;
            page.loadError = "";
        });
    }

    function scheduleSave() {
        if (page.loading || !page.loaded) return;
        page.saveError = "";
        page.savedText = "";
        saveTimer.restart();
    }

    function saveSettings() {
        saveTimer.stop();
        if (!page.loaded) return;
        page.saving = true;
        page.saveError = "";
        page.savedText = "";
        var patch = {
            sync: { interval_minutes: Math.max(5, Math.min(10080, Math.round(syncSpin.value))) },
            cache: { max_mb: Math.max(64, Math.min(102400, Math.round(cacheSpin.value))) }
        };
        Api.patch(page.effectiveUrl, "/api/config", patch, function(ok, status, data, detail) {
            page.saving = false;
            if (ok) {
                page.savedText = i18n("Cambios guardados");
            } else {
                page.saveError = detail || i18n("No se pudieron guardar los cambios.");
            }
        });
    }

    Component.onCompleted: {
        page.probe();
        page.loadSettings();
    }
    onEffectiveUrlChanged: {
        page.probe();
        page.loaded = false;
        page.loadError = "";
        page.loadSettings();
    }

    // ------------------------------------------------------------- interfaz
    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        // ============================================================ servicio
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: serviceForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: serviceForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Servicio local")
                    font.weight: Font.DemiBold
                }

                QQC.TextField {
                    id: backendField
                    Kirigami.FormData.label: i18n("Dirección:")
                    placeholderText: "http://127.0.0.1:8765"
                    Layout.minimumWidth: Kirigami.Units.gridUnit * 18
                    onEditingFinished: {
                        var fixed = page.normalizeUrl(text);
                        if (fixed !== text) text = fixed;
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Déjalo así salvo que hayas cambiado el puerto del servicio. Pulsa «Aplicar» para guardar la dirección en el widget; el resto de ajustes se guardan solos en el servicio.")
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Conexión:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.Button {
                        text: i18n("Probar")
                        icon.name: "network-connect"
                        enabled: !page.probeBusy
                        onClicked: page.probe()
                    }
                    QQC.Button {
                        text: i18n("Abrir a pantalla completa")
                        icon.name: "view-fullscreen"
                        enabled: !page.probeBusy
                        onClicked: page.openFullscreen()
                    }
                    QQC.Button {
                        text: i18n("Abrir asistente web")
                        icon.name: "settings-configure"
                        onClicked: page.openSettings()
                    }
                }

                QQC.Label {
                    visible: page.probeStatus !== ""
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    color: page.probeOk ? Kirigami.Theme.positiveTextColor : Kirigami.Theme.negativeTextColor
                    text: page.probeStatus
                }
            }
        }

        // ================================================== sincronización y caché
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: syncForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: syncForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Sincronización y caché")
                    font.weight: Font.DemiBold
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Resincronizar cada:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.SpinBox {
                        id: syncSpin
                        from: 5
                        to: 10080
                        stepSize: 30
                        editable: true
                        value: 360
                        onValueChanged: page.scheduleSave()
                    }
                    QQC.Label {
                        text: i18n("minutos")
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Entre 5 minutos y 7 días (10080). Google caduca las direcciones de las fotos de los álbumes compartidos y del modo web, por eso hay que volver a leer la lista de vez en cuando. Cada 360 minutos (6 horas) es un buen equilibrio. Las fotos importadas con Picker no necesitan resincronizarse.")
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Caché de imágenes:")
                    spacing: Kirigami.Units.smallSpacing
                    QQC.SpinBox {
                        id: cacheSpin
                        from: 64
                        to: 102400
                        stepSize: 64
                        editable: true
                        value: 1024
                        onValueChanged: page.scheduleSave()
                    }
                    QQC.Label {
                        text: i18n("MB")
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Guarda copias redimensionadas para que el cambio de foto sea instantáneo. Al superar el límite se borran las menos usadas. Mínimo 64 MB.")
                }

                QQC.Label {
                    visible: page.savedText !== "" || page.saving
                    text: page.saving ? i18n("Guardando…") : page.savedText
                    font: Kirigami.Theme.smallFont
                    color: Kirigami.Theme.positiveTextColor
                }

                Kirigami.InlineMessage {
                    Layout.fillWidth: true
                    visible: page.loadError !== "" || page.saveError !== ""
                    type: Kirigami.MessageType.Error
                    text: page.loadError !== "" ? page.loadError : page.saveError
                }
            }
        }

        // ================================================================ ayuda
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: helpLayout.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            ColumnLayout {
                id: helpLayout
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.smallSpacing

                QQC.Label {
                    Layout.fillWidth: true
                    text: i18n("Cómo se usa el marco")
                    font.weight: Font.DemiBold
                }

                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    text: i18n("En el widget: la rueda del ratón o los botones cambian de foto, y un doble clic abre la ventana a pantalla completa. Si el widget está en el panel, un doble clic en su icono también abre la pantalla completa.\n\nEn la ventana a pantalla completa: ← y → cambian de foto, Espacio pausa, F alterna pantalla completa y Esc cierra. Al mover el ratón aparecen los controles.")
                }

                QQC.Label {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font: Kirigami.Theme.smallFont
                    opacity: 0.75
                    text: i18n("Las tres formas de conseguir fotos (modo web, álbumes compartidos y Picker), el aspecto y el clima se configuran en las pestañas Fotos, Aspecto y Clima de esta ventana, o en el asistente web del servicio local.")
                }
            }
        }
    }
}
