// Fix AGP AndroidLocationsException caused by environment variable collision
try {
    val processEnvClass = Class.forName("java.lang.ProcessEnvironment")

    val ciEnvField = processEnvClass.getDeclaredField("theCaseInsensitiveEnvironment")
    ciEnvField.isAccessible = true
    @Suppress("UNCHECKED_CAST")
    val map = ciEnvField.get(null) as? MutableMap<String, String>
    if (map != null) {
        map.remove("ANDROID_PREFS_ROOT")
        println("Successfully cleared ANDROID_PREFS_ROOT from process environment.")
    }
} catch (e: Throwable) {
    println("Could not clear ANDROID_PREFS_ROOT: ${e.javaClass.simpleName} - ${e.message}")
}

pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "KartTelemetrySuite"
include(":wear-logger")
include(":mobile-gateway")
