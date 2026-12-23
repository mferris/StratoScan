// The maintainer's own phones: marked "Mine" on /fleet (owner_phones, the
// "(yours)" mark of tailnet.js), still paired with a radar, and not a
// radar's key. One test, shared by flight times (flights.js) and watch
// alerts (watches.js), so the two can never disagree about who that is.

// As a condition on `phone`, a column or a numbered parameter.
export const ownersPhoneSql = phone => `EXISTS (SELECT 1 FROM owner_phones o
         JOIN pairings op ON op.phone = o.phone
        WHERE o.phone = ${phone}
          AND op.unit <> ${phone}
          AND NOT EXISTS (SELECT 1 FROM units ox WHERE ox.id = ${phone}))`;

export const ownersPhone = async (db, phone) =>
  !!(await db.prepare(`SELECT 1 AS ok WHERE ${ownersPhoneSql('?1')}`).bind(phone).first());
