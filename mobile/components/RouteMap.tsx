import { useMemo, useRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MapView, { Marker, Polyline, PROVIDER_GOOGLE } from 'react-native-maps';

import type { Plan } from '@/lib/api';
import { availabilityColor } from '@/lib/availability';
import { decodePolyline } from '@/lib/polyline';
import { chargeNumbers } from '@/lib/stops';
import { darkMapStyle, useTheme } from '@/lib/theme';

/** Google map (required for Google Places content) with the route and numbered stops. */
export function RouteMap({ plan, onStopPress }: { plan: Plan; onStopPress?: (chargerId: string) => void }) {
  const t = useTheme();
  const ref = useRef<MapView>(null);
  const coords = useMemo(() => decodePolyline(plan.polyline ?? ''), [plan.polyline]);
  const numbers = chargeNumbers(plan.stops);
  return (
    <MapView
      ref={ref}
      style={StyleSheet.absoluteFill}
      provider={PROVIDER_GOOGLE}
      customMapStyle={t.dark ? darkMapStyle : []}
      showsUserLocation
      onMapReady={() =>
        coords.length > 1 &&
        ref.current?.fitToCoordinates(coords, { edgePadding: { top: 40, right: 40, bottom: 40, left: 40 }, animated: false })
      }
    >
      {coords.length > 1 ? <Polyline coordinates={coords} strokeColor={t.accent} strokeWidth={5} /> : null}
      {plan.origin ? <Marker coordinate={{ latitude: plan.origin.lat, longitude: plan.origin.lon }} title={plan.origin.name} /> : null}
      {plan.destination ? (
        <Marker coordinate={{ latitude: plan.destination.lat, longitude: plan.destination.lon }} title={plan.destination.name} />
      ) : null}
      {plan.stops.map((stop) => {
        if (stop.kind !== 'charge') return null;
        const color = availabilityColor(stop.availability, t);
        return (
          <Marker
            key={stop.index}
            coordinate={{ latitude: stop.lat, longitude: stop.lon }}
            title={stop.name}
            onCalloutPress={() => stop.charger && onStopPress?.(stop.charger.id)}
          >
            <View style={[s.pin, { backgroundColor: color }]}>
              <Text style={s.pinText}>{numbers.get(stop.index)}</Text>
            </View>
          </Marker>
        );
      })}
    </MapView>
  );
}

const s = StyleSheet.create({
  pin: { width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: '#fff' },
  pinText: { color: '#fff', fontWeight: '800' },
});
