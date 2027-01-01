# Only write new views at the end. Any error rolls back the complete step
# in librelane_plugin_read_buffers.py, including partially inserted buffers.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb
set_propagated_clock [all_clocks]
set block [ord::get_db_block]

proc buffer_terminal {pin name master y} {
    global block
    if {$pin eq "NULL" || $master eq "NULL"} {error "missing terminal or cell for $name"}
    set old [$pin getNet]
    if {$old eq "NULL" || [$block findInst $name] ne "NULL" ||
            [$block findNet ${name}_local] ne "NULL"} {error "invalid net or duplicate $name"}
    set x [[$pin getBBox] xMin]
    set new [odb::dbNet_create $block ${name}_local]
    set buf [odb::dbInst_create $block $master $name]
    $buf setLocation [expr {$x - [$master getWidth] / 2}] $y
    $buf setPlacementStatus PLACED
    odb::dbITerm_disconnect $pin
    odb::dbITerm_connect $pin $new
    if {[[$pin getMTerm] getIoType] eq "OUTPUT"} {
        odb::dbITerm_connect [$buf findITerm A] $new
        odb::dbITerm_connect [$buf findITerm X] $old
    } else {
        odb::dbITerm_connect [$buf findITerm A] $old
        odb::dbITerm_connect [$buf findITerm X] $new
    }
    puts "Isolated $name on [$old getName]"
}

# Anchor each starting point to the transformed pin and the facing SRAM
# edge. Incremental detailed placement finds legal sites in the channel.
proc isolate_sram_pin {memory terminal name} {
    global block
    set inst [$block findInst ${memory}_memory.sram]
    if {$inst eq "NULL"} {error "missing $memory SRAM"}
    set pin [$inst findITerm $terminal]
    if {$pin eq "NULL"} {error "missing $memory SRAM pin $terminal"}
    set master [[ord::get_db] findMaster sg13cmos5l_buf_4]
    set h [$master getHeight]
    set box [$inst getBBox]
    if {[[$pin getBBox] yMin] < ([$box yMin] + [$box yMax]) / 2} {
        set y [expr {([$box yMin] / $h - 3) * $h}]
    } else {
        set rows [expr {[[$pin getMTerm] getIoType] eq "INPUT" ? 3 : 2}]
        set y [expr {(([$box yMax] + $h - 1) / $h + $rows) * $h}]
    }
    buffer_terminal $pin eco_${memory}_$name $master $y
}

# These read lines approached or exceeded 64 fF after extraction. Global
# routing alone underestimated their loads. Keep margin for route changes.
foreach i {0 1 3 5 6 7 8 9 10 11 12 13 14 15} {
    isolate_sram_pin data [format {A_DOUT[%d]} $i] DOUT_$i
}
foreach i {8 9 12 13 14 15} {
    isolate_sram_pin program [format {A_DOUT[%d]} $i] DOUT_$i
}
isolate_sram_pin program {A_DIN[15]} DIN_15
isolate_sram_pin data A_MEN MEN_0

# Fast-corner endpoints below 70 ps in either prior extraction. Identify
# each register by the RTL signal on Q, independent of synthesis numbering.
set master [[ord::get_db] findMaster sg13cmos5l_buf_1]
foreach {bank word bit} {
    crc 0 13  crc 0 14  r 5 12  r 8 12  r 9 12  r 0 14  r 2 12  r 2 5
} {
    set q [format {threads.%s\[%d\]\[%d\]} $bank $word $bit]
    set net [$block findNet $q]
    if {$net eq "NULL"} {error "missing register net $q"}
    set drivers {}
    foreach term [$net getITerms] {
        set port [$term getMTerm]
        if {[$port getIoType] eq "OUTPUT" && [$port getName] eq "Q"} {
            lappend drivers [$term getInst]
        }
    }
    if {[llength $drivers] != 1} {error "expected one register driving $q"}
    set d [[lindex $drivers 0] findITerm D]
    if {$d eq "NULL"} {error "missing D input for $q"}
    buffer_terminal $d eco_hold_${bank}_${word}_$bit $master [[$d getBBox] yMin]
}
global_connect
source $::env(SCRIPTS_DIR)/openroad/common/dpl_cell_pad.tcl
detailed_placement -incremental
check_placement -verbose
source $::env(SCRIPTS_DIR)/openroad/common/grt.tcl
source $::env(SCRIPTS_DIR)/openroad/common/set_rc.tcl
estimate_parasitics -global_routing
write_views
