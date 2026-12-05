"""Record layouts of the FCC ULS public access licence files used here.

Transcribed from the FCC's own SQL definitions, edition dated 2026-07-07
(HTTP Last-Modified 08 Jul 2026), SOURCE_DDL_URL below. The FCC change log for
that edition (SOURCE_CHANGELOG_URL) lists, for these record types, only a move
from char to varchar and LO.structure_type widening from char(7) to
varchar(10): no field was added, removed or reordered against the 2025-04-17
edition. The same edition notes that unique_system_identifier values are not
in sequential order within the files, so nothing here assumes they are.

Field order matters: each ``XX.dat`` line inside a licence zip is pipe-separated
in this order.
"""

from __future__ import annotations

from ..schema import Field, _f

SOURCE_DDL_URL = ("https://www.fcc.gov/sites/default/files/"
                  "public_access_database_definitions_sql_20260707.txt")
SOURCE_CHANGELOG_URL = "https://www.fcc.gov/sites/default/files/SQL_Change_log_2026_07_07_version.txt"
SOURCE_EDITION = "2026-07-07"
COMPLETE_FILE_BASE_URL = "https://data.fcc.gov/download/pub/uls/complete/"

# Weekly complete licence files, one zip per family of radio services. Each zip
# holds many more record types than RECORDS; the rest are listed in the build
# report and not ingested.
FAMILIES = {
    "micro": "l_micro.zip",    # Part 101 and 74 fixed microwave: directional antennas and paths
    "cell": "l_cell.zip",      # site-based cellular (CL)
    "lmpriv": "l_LMpriv.zip",  # private land mobile
    "lmcomm": "l_LMcomm.zip",  # commercial land mobile
    "paging": "l_paging.zip",
}
RECORDS = ("HD", "EN", "LO", "AN", "FR", "PA", "EM")

LAYOUTS: dict[str, tuple[Field, ...]] = {
    "HD": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
license_status varchar(1)
radio_service_code varchar(2)
grant_date varchar(10)
expired_date varchar(10)
cancellation_date varchar(10)
eligibility_rule_num varchar(10)
applicant_type_code_reserved varchar(1)
alien varchar(1)
alien_government varchar(1)
alien_corporation varchar(1)
alien_officer varchar(1)
alien_control varchar(1)
revoked varchar(1)
convicted varchar(1)
adjudged varchar(1)
involved_reserved varchar(1)
common_carrier varchar(1)
non_common_carrier varchar(1)
private_comm varchar(1)
fixed varchar(1)
mobile varchar(1)
radiolocation varchar(1)
satellite varchar(1)
developmental_or_sta varchar(1)
interconnected_service varchar(1)
certifier_first_name varchar(20)
certifier_mi varchar(1)
certifier_last_name varchar(20)
certifier_suffix varchar(3)
certifier_title varchar(40)
sex varchar(1)
african_american varchar(1)
native_american varchar(1)
hawaiian varchar(1)
asian varchar(1)
white varchar(1)
ethnicity varchar(1)
effective_date varchar(10)
last_action_date varchar(10)
auction_id int
reg_stat_broad_serv varchar(1)
band_manager varchar(1)
type_serv_broad_serv varchar(1)
alien_ruling varchar(1)
licensee_name_change varchar(1)
whitespace_ind varchar(1)
additional_cert_choice varchar(1)
additional_cert_answer varchar(1)
discontinuation_ind varchar(1)
regulatory_compliance_ind varchar(1)
eligibility_cert_900 varchar(1)
transition_plan_cert_900 varchar(1)
return_spectrum_cert_900 varchar(1)
payment_cert_900 varchar(1)
"""),  # 59 fields
    "EN": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
entity_type varchar(2)
licensee_id varchar(9)
entity_name varchar(200)
first_name varchar(20)
mi varchar(1)
last_name varchar(20)
suffix varchar(3)
phone varchar(10)
fax varchar(10)
email varchar(50)
street_address varchar(60)
city varchar(20)
state varchar(2)
zip_code varchar(9)
po_box varchar(20)
attention_line varchar(35)
sgin varchar(3)
frn varchar(10)
applicant_type_code varchar(1)
applicant_type_other varchar(40)
status_code varchar(1)
status_date datetime
lic_category_code varchar(1)
linked_license_id numeric(9,0)
linked_callsign varchar(10)
"""),  # 30 fields
    "LO": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
location_action_performed varchar(1)
location_type_code varchar(1)
location_class_code varchar(1)
location_number int
site_status varchar(1)
corresponding_fixed_location int
location_address varchar(80)
location_city varchar(20)
location_county varchar(60)
location_state varchar(2)
radius_of_operation numeric(5,1)
area_of_operation_code varchar(1)
clearance_indicator varchar(1)
ground_elevation numeric(7,1)
lat_degrees int
lat_minutes int
lat_seconds numeric(3,1)
lat_direction varchar(1)
long_degrees int
long_minutes int
long_seconds numeric(3,1)
long_direction varchar(1)
max_lat_degrees int
max_lat_minutes int
max_lat_seconds numeric(3,1)
max_lat_direction varchar(1)
max_long_degrees int
max_long_minutes int
max_long_seconds numeric(3,1)
max_long_direction varchar(1)
nepa varchar(1)
quiet_zone_notification_date varchar(10)
tower_registration_number varchar(10)
height_of_support_structure numeric(7,1)
overall_height_of_structure numeric(7,1)
structure_type varchar(10)
airport_id varchar(4)
location_name varchar(20)
units_hand_held int
units_mobile int
units_temp_fixed int
units_aircraft int
units_itinerant int
status_code varchar(1)
status_date datetime
earth_agree varchar(1)
"""),  # 51 fields
    "AN": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
antenna_action_performed varchar(1)
antenna_number int
location_number int
receive_zone_code varchar(6)
antenna_type_code varchar(1)
height_to_tip numeric(5,1)
height_to_center_raat numeric(5,1)
antenna_make varchar(25)
antenna_model varchar(25)
tilt numeric(3,1)
polarization_code varchar(5)
beamwidth numeric(4,1)
gain numeric(4,1)
azimuth numeric(4,1)
height_above_avg_terrain numeric(5,1)
diversity_height numeric(5,1)
diversity_gain numeric(4,1)
diversity_beam numeric(4,1)
reflector_height numeric(5,1)
reflector_width numeric(4,1)
reflector_separation numeric(5,1)
repeater_seq_num int
back_to_back_tx_dish_gain numeric(4,1)
back_to_back_rx_dish_gain numeric(4,1)
location_name varchar(20)
passive_repeater_id int
alternative_cgsa_method varchar(1)
path_number int
line_loss numeric(3,1)
status_code varchar(1)
status_date datetime
psd_nonpsd_methodology varchar(10)
maximum_erp numeric(15,3)
"""),  # 38 fields
    "FR": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
frequency_action_performed varchar(1)
location_number int
antenna_number int
class_station_code varchar(4)
op_altitude_code varchar(2)
frequency_assigned numeric(16,8)
frequency_upper_band numeric(16,8)
frequency_carrier numeric(16,8)
time_begin_operations int
time_end_operations int
power_output numeric(15,3)
power_erp numeric(15,3)
tolerance numeric(6,5)
frequency_ind varchar(1)
status varchar(1)
eirp numeric(7,1)
transmitter_make varchar(25)
transmitter_model varchar(25)
auto_transmitter_power_control varchar(1)
cnt_mobile_units int
cnt_mob_pagers int
freq_seq_id int
status_code varchar(1)
status_date datetime
date_first_used datetime
"""),  # 30 fields
    "PA": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
callsign varchar(10)
path_action_performed varchar(1)
path_number int
transmit_location_number int
transmit_antenna_number int
receiver_location_number int
receiver_antenna_number int
mas_dems_subtype varchar(2)
path_type_desc varchar(20)
passive_receiver_indicator varchar(1)
country_code varchar(3)
interference_to_gso varchar(1)
receiver_callsign varchar(10)
angular_sep numeric(3,2)
cert_no_alternative varchar(1)
cert_no_interference varchar(1)
status_code varchar(1)
status_date datetime
link_start_date datetime
link_end_date datetime
"""),  # 24 fields
    "EM": _f("""
record_type varchar(2)
unique_system_identifier numeric(9,0)
uls_file_number varchar(14)
ebf_number varchar(30)
call_sign varchar(10)
location_number int
antenna_number int
frequency_assigned numeric(16,8)
emission_action_performed varchar(1)
emission_code varchar(10)
digital_mod_rate numeric(8,1)
digital_mod_type varchar(255)
frequency_number int
status_code varchar(1)
status_date datetime
emission_sequence_id int
"""),  # 16 fields
}


def table_name(record_type: str) -> str:
    """Bronze and silver table for a record type, shared by every family: ``uls_hd``."""
    return f"uls_{record_type.lower()}"


def all_tables() -> list[tuple[str, str]]:
    return [(table_name(rt), rt) for rt in RECORDS]
