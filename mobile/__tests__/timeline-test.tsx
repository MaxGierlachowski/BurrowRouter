import { fireEvent, render } from '@testing-library/react-native';

import { Timeline } from '@/components/Timeline';
import { plan } from '@/test-utils/fixtures';

describe('<Timeline />', () => {
  test('shows start, stop with SoC window and availability, destination', async () => {
    const { getByText } = await render(<Timeline plan={plan} />);
    getByText('Wien Floridsdorf');
    getByText('Petrol Maribor Tezno');
    getByText(/Ankunft 23 % → Abfahrt 70 % · 18 min/);
    getByText(/3\/6 frei · vor 2 min/);
    getByText('Zagreb');
    getByText(/Ankunft .* · 16 %/);
  });

  test('tapping a stop shows alternatives and actions', async () => {
    const onPin = jest.fn();
    const { getByText } = await render(<Timeline plan={plan} actions={{ onPin }} />);
    await fireEvent.press(getByText('Petrol Maribor Tezno'));
    getByText('Keine Alternativen in der Nähe.');
    await fireEvent.press(getByText('Stopp behalten'));
    expect(onPin).toHaveBeenCalledWith(plan.stops[0]);
  });

  test('stale availability is marked as probable', async () => {
    const stale = {
      ...plan,
      stops: [{ ...plan.stops[0], availability: { ...plan.stops[0].availability, age_minutes: 40, probable: true } }],
    };
    const { getByText } = await render(<Timeline plan={stale} />);
    getByText(/vermutlich/);
  });
});
