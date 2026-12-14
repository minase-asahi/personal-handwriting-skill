"""Build an inference-only bank. Training inputs and weights stay in memory or local staging."""
import string

import profiles


def usable_keys(ink):
    from fit_mixed import usable
    return {k for k, entries in ink.items()
            if len(k) == 1 and k in string.ascii_letters + string.digits and any(map(usable, entries))}


def train(bank, refs, device, *, validation=None, test=None):
    # Import the optional stack only after checking the selected captures and SDT output.
    import fit_han
    import fit_mixed

    holdouts = dict(validation=validation, test=test) if validation or test else {}
    generated, pressure, han = fit_han.fit(refs, bank.generated, device, **holdouts)
    if (han['train_count'] != len(refs) or generated.keys() != bank.generated.keys()
            or pressure.keys() != generated.keys()):
        raise ValueError('笔画训练数或导出字表与预期不符，未生成发布版。')
    extra, words, mixed = fit_mixed.fit(bank.direct, profiles.standard(), device)
    present = usable_keys(bank.direct)
    report = dict(han=han, mixed=mixed,
                  missing_letters=''.join(c for c in string.ascii_letters if c not in present),
                  missing_digits=''.join(c for c in string.digits if c not in present))
    paired = {key for key, records in bank.direct.items()
              if key in extra and any(map(fit_mixed.usable, records))}
    return profiles.Bank({}, generated, extra, pressure, words, frozenset(refs) | paired), report
