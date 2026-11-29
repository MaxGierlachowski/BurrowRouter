// Google Maps keys for the native map (PROVIDER_GOOGLE). app.json cannot read env vars.
// Set GOOGLE_MAPS_ANDROID_KEY / GOOGLE_MAPS_IOS_KEY when building a development build.
module.exports = ({ config }) => ({
  ...config,
  plugins: [
    ...(config.plugins ?? []),
    [
      'react-native-maps',
      {
        androidGoogleMapsApiKey: process.env.GOOGLE_MAPS_ANDROID_KEY,
        iosGoogleMapsApiKey: process.env.GOOGLE_MAPS_IOS_KEY,
      },
    ],
  ],
});
