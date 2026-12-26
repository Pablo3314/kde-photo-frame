// Aspecto del marco: tiempos, transiciones, reloj, fecha, clima e información.
// Los ajustes se guardan en el servicio local y se aplican al momento.
import QtQuick
import QtQuick.Controls as QQC
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.kcmutils as KCM
import "configApi.js" as Api

KCM.SimpleKCM {
    id: page

    readonly property string backendUrl: Api.normalizeUrl(
        (typeof plasmoid !== "undefined" && plasmoid.configuration)
            ? plasmoid.configuration.backendUrl : "")
    readonly property int contentMaxWidth: Kirigami.Units.gridUnit * 46
    readonly property color subtleColor: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.14)
    readonly property color cardColor: Kirigami.Theme.alternateBackgroundColor

    readonly property var transitionValues: ["kenburns", "fade", "none"]
    readonly property var fitValues: ["auto", "cover", "contain"]
    readonly property var cornerValues: ["topRight", "topLeft", "bottomRight", "bottomLeft"]

    // Valores actuales (se rellenan desde /api/config).
    property bool loading: true
    property bool loaded: false
    property string loadError: ""
    property int slideInterval: 20
    property string transition: "kenburns"
    property string fitMode: "auto"
    property bool showClock: true
    property bool showDate: true
    property bool showWeather: true
    property bool showPhotoInfo: true
    property bool use24h: true
    property string clockCorner: "topRight"
    property bool shuffle: true
    property real dim: 0.35
    property bool weatherEnabled: false

    property bool saving: false
    property string savedText: ""
    property string saveError: ""

    readonly property string saveStatus: {
        if (page.saving) return i18n("Guardando…");
        if (page.savedText !== "") return page.savedText;
        return "";
    }

    Timer {
        id: saveTimer
        interval: 400
        repeat: false
        onTriggered: page.save()
    }

    function load() {
        Api.get(page.backendUrl, "/api/config", function(ok, status, data, detail) {
            if (!ok || !data || !data.appearance) {
                page.loadError = detail || i18n("No se pudo leer la configuración del servicio local.");
                page.loading = false;
                return;
            }
            var a = data.appearance;
            page.loading = true;
            page.slideInterval = Number(a.slide_interval) || 20;
            page.transition = String(a.transition || "kenburns");
            page.fitMode = String(a.fit_mode || "auto");
            page.showClock = a.show_clock !== false;
            page.showDate = a.show_date !== false;
            page.showWeather = a.show_weather !== false;
            page.showPhotoInfo = a.show_photo_info !== false;
            page.use24h = a.use_24h !== false;
            page.clockCorner = String(a.clock_corner || "topRight");
            page.shuffle = a.shuffle !== false;
            page.dim = Math.max(0, Math.min(0.85, Number(a.dim)));
            page.weatherEnabled = !!(data.weather && data.weather.enabled);
            page.loading = false;
            page.loaded = true;
            page.loadError = "";
        });
    }

    function payload() {
        return {
            appearance: {
                slide_interval: Math.max(5, Math.min(3600, Math.round(page.slideInterval))),
                transition: page.transition,
                fit_mode: page.fitMode,
                show_clock: page.showClock,
                show_date: page.showDate,
                show_weather: page.showWeather,
                show_photo_info: page.showPhotoInfo,
                use_24h: page.use24h,
                clock_corner: page.clockCorner,
                shuffle: page.shuffle,
                dim: Math.min(0.85, Math.round(page.dim * 100) / 100)
            }
        };
    }

    function scheduleSave() {
        if (page.loading || !page.loaded) return;
        page.saveError = "";
        page.savedText = "";
        saveTimer.restart();
    }

    function save() {
        saveTimer.stop();
        page.saving = true;
        page.saveError = "";
        page.savedText = "";
        Api.patch(page.backendUrl, "/api/config", page.payload(), function(ok, status, data, detail) {
            page.saving = false;
            if (ok) {
                page.savedText = i18n("Cambios guardados");
            } else {
                page.saveError = detail || i18n("No se pudieron guardar los cambios.");
            }
        });
    }

    Component.onCompleted: page.load()
    onBackendUrlChanged: {
        page.loaded = false;
        page.loadError = "";
        page.load();
    }

    // ------------------------------------------------------------- interfaz
    ColumnLayout {
        spacing: Kirigami.Units.largeSpacing

        RowLayout {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            spacing: Kirigami.Units.smallSpacing

            QQC.Label {
                Layout.fillWidth: true
                text: i18n("Estos ajustes se guardan automáticamente en el servicio y se aplican al widget y a la ventana a pantalla completa.")
                font: Kirigami.Theme.smallFont
                opacity: 0.8
                wrapMode: Text.WordWrap
            }
            QQC.Label {
                visible: page.saveStatus !== ""
                text: page.saveStatus
                font: Kirigami.Theme.smallFont
                color: Kirigami.Theme.positiveTextColor
            }
        }

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            visible: page.loadError !== "" || page.saveError !== ""
            type: Kirigami.MessageType.Error
            text: page.loadError !== "" ? page.loadError : page.saveError
        }

        // ========================================================== reproducción
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: playbackForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: playbackForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Reproducción")
                    font.weight: Font.DemiBold
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Tiempo entre fotos:")

                    QQC.Slider {
                        id: intervalSlider
                        from: 5
                        to: 300
                        stepSize: 5
                        value: Math.min(300, page.slideInterval)
                        Layout.preferredWidth: Kirigami.Units.gridUnit * 14
                        onMoved: {
                            page.slideInterval = Math.round(value);
                            page.scheduleSave();
                        }
                    }
                    QQC.SpinBox {
                        id: intervalSpin
                        from: 5
                        to: 3600
                        stepSize: 1
                        editable: true
                        value: page.slideInterval
                        onValueChanged: {
                            if (page.loading) return;
                            if (page.slideInterval !== value) {
                                page.slideInterval = value;
                                page.scheduleSave();
                            }
                        }
                    }
                    QQC.Label {
                        text: i18n("segundos")
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    text: i18n("Entre 5 segundos y 1 hora. Un valor de 20 a 60 segundos suele ser lo más agradable.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }

                QQC.ComboBox {
                    Kirigami.FormData.label: i18n("Transición:")
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 22
                    model: [
                        i18n("Zoom y paneo suave (Ken Burns) con fundido"),
                        i18n("Fundido suave"),
                        i18n("Cambio directo, sin efecto")
                    ]
                    currentIndex: Math.max(0, page.transitionValues.indexOf(page.transition))
                    onActivated: function(index) {
                        page.transition = page.transitionValues[index];
                        page.scheduleSave();
                    }
                }

                QQC.ComboBox {
                    Kirigami.FormData.label: i18n("Encuadre de la foto:")
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 22
                    model: [
                        i18n("Automático (rellena o desenfoca según la foto)"),
                        i18n("Rellenar toda la pantalla (recorta lo que sobra)"),
                        i18n("Ver la foto completa con fondo desenfocado")
                    ]
                    currentIndex: Math.max(0, page.fitValues.indexOf(page.fitMode))
                    onActivated: function(index) {
                        page.fitMode = page.fitValues[index];
                        page.scheduleSave();
                    }
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Orden:")
                    text: i18n("Orden aleatorio (mezcla las fotos)")
                    checked: page.shuffle
                    onToggled: {
                        page.shuffle = checked;
                        page.scheduleSave();
                    }
                }
            }
        }

        // ================================================== reloj, fecha y clima
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: clockForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: clockForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Reloj, fecha y clima")
                    font.weight: Font.DemiBold
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Reloj:")
                    text: i18n("Mostrar la hora")
                    checked: page.showClock
                    onToggled: {
                        page.showClock = checked;
                        page.scheduleSave();
                    }
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Fecha:")
                    text: i18n("Mostrar la fecha")
                    checked: page.showDate
                    onToggled: {
                        page.showDate = checked;
                        page.scheduleSave();
                    }
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Formato:")
                    text: i18n("Usar formato de 24 horas")
                    checked: page.use24h
                    onToggled: {
                        page.use24h = checked;
                        page.scheduleSave();
                    }
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Clima:")
                    text: i18n("Mostrar el tiempo")
                    checked: page.showWeather
                    onToggled: {
                        page.showWeather = checked;
                        page.scheduleSave();
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    text: page.weatherEnabled
                        ? i18n("El clima está activado. Puedes cambiar la ubicación en la pestaña Clima.")
                        : i18n("El clima todavía no está activado. Actívalo y elige una ubicación en la pestaña Clima.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }

                QQC.ComboBox {
                    Kirigami.FormData.label: i18n("Esquina del reloj:")
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 18
                    model: [
                        i18n("Arriba a la derecha"),
                        i18n("Arriba a la izquierda"),
                        i18n("Abajo a la derecha"),
                        i18n("Abajo a la izquierda")
                    ]
                    currentIndex: Math.max(0, page.cornerValues.indexOf(page.clockCorner))
                    onActivated: function(index) {
                        page.clockCorner = page.cornerValues[index];
                        page.scheduleSave();
                    }
                }
            }
        }

        // ===================================================== información y ambiente
        Rectangle {
            Layout.fillWidth: true
            Layout.maximumWidth: page.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            implicitHeight: infoForm.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius
            color: page.cardColor
            border.width: 1
            border.color: page.subtleColor

            Kirigami.FormLayout {
                id: infoForm
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: Kirigami.Units.largeSpacing

                QQC.Label {
                    Kirigami.FormData.isSection: true
                    text: i18n("Información y ambiente")
                    font.weight: Font.DemiBold
                }

                QQC.CheckBox {
                    Kirigami.FormData.label: i18n("Información de la foto:")
                    text: i18n("Mostrar el álbum y la fecha de la foto")
                    checked: page.showPhotoInfo
                    onToggled: {
                        page.showPhotoInfo = checked;
                        page.scheduleSave();
                    }
                }

                RowLayout {
                    Kirigami.FormData.label: i18n("Oscurecer la foto:")

                    QQC.Slider {
                        from: 0
                        to: 0.85
                        stepSize: 0.05
                        value: page.dim
                        Layout.preferredWidth: Kirigami.Units.gridUnit * 14
                        onMoved: {
                            page.dim = value;
                            page.scheduleSave();
                        }
                    }
                    QQC.Label {
                        Layout.minimumWidth: Kirigami.Units.gridUnit * 3
                        text: i18n("%1 %", Math.round(page.dim * 100))
                    }
                }

                QQC.Label {
                    Layout.fillWidth: true
                    Layout.maximumWidth: Kirigami.Units.gridUnit * 28
                    text: i18n("Ayuda a que el reloj se lea mejor sobre fotos claras. El 0 % no oscurece nada.")
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    wrapMode: Text.WordWrap
                }
            }
        }
    }
}
