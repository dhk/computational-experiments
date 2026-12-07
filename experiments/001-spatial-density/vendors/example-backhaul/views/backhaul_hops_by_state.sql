select tx.structure_state_code as transmit_state,
       count(*) as hops,
       round(avg(p.length_km), 1) as avg_length_km,
       sum(case when tx.structure_state_code <> rx.structure_state_code then 1 else 0 end) as hops_crossing_state_lines
from uls_fact_microwave_path p
join dim_structure tx on tx.structure_sk = p.transmit_structure_sk
join dim_structure rx on rx.structure_sk = p.receiver_structure_sk
where p.snapshot_date = (select max(snapshot_date) from uls_fact_microwave_path)
group by tx.structure_state_code
order by hops desc, transmit_state
