% Check that EEGLAB and FieldTrip read the files from write_recording.py correctly.

data_uv = 100 * (1:3)' + (0:999);
labels = {'Cz', 'T7', 'Fp1'};
latencies = [11, 501];  % MATLAB counts samples from 1
codes = {'S1', 'S23'};

for fmt = {'binary_float32', 'binary_int16'}
    fname = [fmt{1} '.vhdr'];

    EEG = pop_loadbv('.', fname);
    assert(max(abs(double(EEG.data(:)) - data_uv(:))) < 1e-3)
    assert(EEG.srate == 250)
    assert(isequal({EEG.chanlocs.labels}, labels))
    assert(isequal([EEG.event.latency], latencies))
    assert(isequal(strrep({EEG.event.type}, ' ', ''), codes))

    hdr = ft_read_header(fname);
    data = ft_read_data(fname);
    event = ft_read_event(fname);
    assert(max(abs(data(:) - data_uv(:))) < 1e-3)
    assert(hdr.Fs == 250)
    assert(isequal(hdr.label(:)', labels))
    assert(isequal([event.sample], latencies))
    assert(isequal(strrep({event.value}, ' ', ''), codes))
end
disp('EEGLAB and FieldTrip read all recordings correctly.')
