-- A backhaul hop: a licensed microwave path whose two ends both sit on a registered
-- ASR structure, in the latest ULS snapshot.
select p.call_sign,
       p.radio_service_code,
       p.path_number,
       tx.registration_number as transmit_registration_number,
       tx.structure_state_code as transmit_state,
       rx.registration_number as receiver_registration_number,
       rx.structure_state_code as receiver_state,
       p.length_km,
       p.bearing_deg,
       p.frequency_min_mhz,
       p.frequency_max_mhz
from uls_fact_microwave_path p
join dim_structure tx on tx.structure_sk = p.transmit_structure_sk
join dim_structure rx on rx.structure_sk = p.receiver_structure_sk
where p.snapshot_date = (select max(snapshot_date) from uls_fact_microwave_path)
