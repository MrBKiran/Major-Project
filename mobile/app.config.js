/**
 * Expo reads this on top of app.json. Everything here comes from the
 * environment, so a build is set up without editing code:
 *
 * EAS_PROJECT_ID        The Expo project's id (expo.dev → the project). Push
 *                       notifications need it: without it the app cannot get a
 *                       push token, and Account says notifications are not
 *                       available in this build.
 * GOOGLE_SERVICES_FILE  Path to the Firebase google-services.json for package
 *                       io.autosaarthi.owner. Android delivers pushes through
 *                       Firebase Cloud Messaging, so an Android build that should
 *                       receive them needs it. Kept out of git (.gitignore).
 * GOOGLE_IOS_URL_SCHEME Google sign-in on iOS needs a URL scheme (the iOS OAuth
 *                       client id, reversed: com.googleusercontent.apps.<id>) for
 *                       Google's sheet to return to the app, and its config plugin
 *                       refuses to run without one. There is no iOS client yet, so
 *                       the plugin is added only when this is set; without it iOS
 *                       builds still work and the Google button simply does not
 *                       complete there. Android needs nothing from the plugin (see
 *                       docs/authentication.md).
 *
 * See docs/notifications.md for setting up pushes end to end.
 */

module.exports = ({ config }) => {
  const out = { ...config };

  const projectId = process.env.EAS_PROJECT_ID;
  if (projectId) {
    out.extra = { ...(config.extra ?? {}), eas: { ...(config.extra?.eas ?? {}), projectId } };
  }

  const googleServices = process.env.GOOGLE_SERVICES_FILE;
  if (googleServices) {
    out.android = { ...(config.android ?? {}), googleServicesFile: googleServices };
  }

  const iosUrlScheme = process.env.GOOGLE_IOS_URL_SCHEME;
  if (iosUrlScheme) {
    out.plugins = [...(config.plugins ?? []), ['@react-native-google-signin/google-signin', { iosUrlScheme }]];
  }
  return out;
};
