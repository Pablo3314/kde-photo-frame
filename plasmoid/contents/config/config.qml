import QtQuick
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: i18n("Fotos")
        icon: "image-x-generic"
        source: "configPhotos.qml"
    }
    ConfigCategory {
        name: i18n("Aspecto")
        icon: "preferences-desktop-color"
        source: "configAppearance.qml"
    }
    ConfigCategory {
        name: i18n("Clima")
        icon: "weather-few-clouds"
        source: "configWeather.qml"
    }
    ConfigCategory {
        name: i18n("General")
        icon: "configure-symbolic"
        source: "configGeneral.qml"
    }
}
