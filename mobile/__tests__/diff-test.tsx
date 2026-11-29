import { fireEvent, render } from '@testing-library/react-native';

import { DiffView } from '@/components/DiffView';
import { diff } from '@/test-utils/fixtures';

describe('<DiffView />', () => {
  test('shows the summary and each change', async () => {
    const { getByText, getByTestId } = await render(<DiffView diff={diff} onAccept={() => {}} onDiscard={() => {}} />);
    expect(getByTestId('diff-summary').props.children).toBe('+1 Stopp · +12 min · Ankunft 21 % statt 14 %');
    getByText('+ neu IONITY Ansfelden');
    getByText('– entfällt SMATRICS Sattledt');
  });

  test('accept and discard call back', async () => {
    const onAccept = jest.fn();
    const onDiscard = jest.fn();
    const { getByText } = await render(<DiffView diff={diff} onAccept={onAccept} onDiscard={onDiscard} />);
    await fireEvent.press(getByText('Übernehmen'));
    await fireEvent.press(getByText('Verwerfen'));
    expect(onAccept).toHaveBeenCalledTimes(1);
    expect(onDiscard).toHaveBeenCalledTimes(1);
  });
});
