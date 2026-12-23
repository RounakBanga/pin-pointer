/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software: you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation, either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#include "pp_engine.h"
#include "pp_hints.h"
#include "pp_text.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <map>
#include <set>
#include <unordered_map>

namespace
{
std::string labelRole( const std::string& aLabel )
{
    auto parts = PP_TEXT::Split( aLabel, ':' );
    return aLabel.find( ':' ) != std::string::npos && parts.size() > 1 ? parts[1] : std::string();
}

std::string labelFamily( const std::string& aLabel )
{
    return PP_TEXT::Split( aLabel, ':' ).front();
}

/// family:role (the label's first two segments), as the Python reference defines it
std::string labelFamilyRole( const std::string& aLabel )
{
    auto parts = PP_TEXT::Split( aLabel, ':' );
    return parts.size() > 1 ? parts[0] + ":" + parts[1] : aLabel;
}

double flag( bool aValue )
{
    return aValue ? 1.0 : 0.0;
}
} // namespace


typedef std::unordered_map<std::string, double> FEATURE_MAP;


/// Features that depend only on the query (pin functions, the net, the board, the file name): computed once per hover.
void PP_ENGINE::queryFeatures( const PP_QUERY& aQuery, FEATURE_MAP& f ) const
{
    // Target pin function flags
    static const std::map<std::string, std::string> funcToFlag = {
        { "gpio", "is_gpio" },          { "adc", "is_adc" },           { "dac", "is_dac" },
        { "i2s_routable", "is_i2s" },   { "spi_routable", "is_spi" },  { "spi_sck", "is_spi" },
        { "spi_mosi", "is_spi" },       { "spi_miso", "is_spi" },      { "spi_ss", "is_spi" },
        { "uart_routable", "is_uart" }, { "uart_tx", "is_uart" },      { "uart_rx", "is_uart" },
        { "i2c_routable", "is_i2c" },   { "i2c_sda", "is_i2c" },       { "i2c_scl", "is_i2c" },
        { "input_only", "is_input_only" }, { "strapping", "is_strapping" },
        { "flash_reserved", "is_flash_reserved" },
        { "power_in", "is_power" },     { "power_out", "is_power" },   { "ground", "is_power" },
        { "reset_enable", "is_reset" }, { "boot_select", "is_boot" },
        { "clock_in", "is_clock" },     { "clock_out", "is_clock" }
    };

    for( const std::string& func : aQuery.pinFunctions )
    {
        auto it = funcToFlag.find( func );

        if( it != funcToFlag.end() )
            f[it->second] = 1.0;
    }

    // Local context
    bool hasPullup = false, hasCap = false, adjI2s = false, adjSpi = false, adjUart = false;

    for( const PP_ATTACHMENT& a : aQuery.netAttachments )
    {
        hasPullup |= a.role == "pullup";
        hasCap |= a.family == "capacitor";

        std::string low = PP_TEXT::Lower( a.label );
        adjI2s |= PP_TEXT::Contains( low, "i2s" );
        adjSpi |= PP_TEXT::Contains( low, "spi" );
        adjUart |= PP_TEXT::Contains( low, "uart" );
    }

    f["n_other_attachments"] = static_cast<double>( aQuery.netAttachments.size() );
    f["has_pullup_on_net"] = flag( hasPullup );
    f["has_cap_on_net"] = flag( hasCap );
    f["adjacent_i2s_signal"] = flag( adjI2s );
    f["adjacent_spi_signal"] = flag( adjSpi );
    f["adjacent_uart_signal"] = flag( adjUart );

    // Global context
    std::string allText;
    int         nIcs = 0;

    for( const PP_BOARD_PART& p : aQuery.boardParts )
        nIcs += p.family == "ic";

    for( const PP_BOARD_PART& p : aQuery.boardParts )
        allText += PP_TEXT::Lower( p.value ) + " ";

    for( const PP_BOARD_PART& p : aQuery.boardParts )
        allText += PP_TEXT::Lower( p.libId ) + " ";

    // ' '.join(values + libs): the Python joins with single spaces between all entries
    {
        std::string joined;
        bool        first = true;

        for( const PP_BOARD_PART& p : aQuery.boardParts )
        {
            joined += ( first ? "" : " " ) + PP_TEXT::Lower( p.value );
            first = false;
        }

        for( const PP_BOARD_PART& p : aQuery.boardParts )
        {
            joined += ( first ? "" : " " ) + PP_TEXT::Lower( p.libId );
            first = false;
        }

        allText = joined;
    }

    auto has = [&]( const char* aNeedle ) { return PP_TEXT::Contains( allText, aNeedle ); };

    f["board_has_usb"] = flag( has( "usb" ) || has( "ch340" ) || has( "cp210" ) );
    f["board_has_sd"] = flag( has( "sd" ) || has( "microsd" ) );
    f["board_has_audio"] = flag( has( "audio" ) || has( "i2s" ) || has( "codec" ) || has( "inmp441" )
                                 || has( "max98357" ) );
    f["board_has_display"] = flag( has( "oled" ) || has( "lcd" ) || has( "display" ) || has( "ssd1306" )
                                   || has( "st7789" ) );
    f["board_has_wifi_bt"] = flag( has( "esp32" ) || has( "wifi" ) || has( "bluetooth" ) );
    f["board_n_parts"] = static_cast<double>( aQuery.boardParts.size() );
    f["board_n_ics"] = nIcs;

    double generic = 1.0;

    for( const PP_HINT& h : aQuery.hints )
    {
        if( h.kind == "filename" )
        {
            std::string name = PP_TEXT::ReplaceAll( PP_TEXT::ReplaceAll( PP_TEXT::Lower( h.text ), ".kicad_sch", "" ), ".sch", "" );
            generic = flag( name == "main" || name == "board" || name == "untitled" || name == "schematic"
                            || name == "sheet" || name == "test" || name == "new" || name.empty() );
            break;
        }
    }

    f["filename_is_generic"] = generic;
}


/// Features of one candidate (Stage 1 statistics, its label, hint similarity, constraints, cross-pin context).
void PP_ENGINE::candidateFeatures( const PP_CANDIDATE& aCandidate, const PP_QUERY& aQuery, FEATURE_MAP& f ) const
{
    // Stage 1 statistics
    f["p_seen"] = aCandidate.pSeen;
    f["log_n_support"] = std::log1p( static_cast<double>( aCandidate.nSupport ) );
    f["backoff_level"] = aCandidate.backoffLevel;
    f["rank_in_shortlist"] = aCandidate.rank;

    // Candidate features
    const std::string family = labelFamily( aCandidate.label );
    const std::string role = labelRole( aCandidate.label );

    f["cand_is_resistor"] = flag( family == "resistor" );
    f["cand_is_capacitor"] = flag( family == "capacitor" );
    f["cand_is_inductor"] = flag( family == "inductor" || family == "ferrite" );
    f["cand_is_diode"] = flag( family == "diode" || family == "tvs_esd" );
    f["cand_is_ic"] = flag( family == "ic" || family == "sensor" || family == "module" );
    f["cand_is_connector"] = flag( family == "connector" );
    f["cand_is_crystal"] = flag( family == "crystal" );
    f["cand_is_switch"] = flag( family == "switch" );
    f["cand_is_led"] = flag( family == "led" );
    f["cand_role_pullup"] = flag( role == "pullup" );
    f["cand_role_pulldown"] = flag( role == "pulldown" );
    f["cand_role_series"] = flag( role == "series" );
    f["cand_role_bypass"] = flag( role == "bypass_to_gnd" || role == "bypass" );
    f["cand_role_peripheral"] = flag( PP_TEXT::StartsWith( role, "peripheral" ) );
    f["cand_role_clock"] = flag( role == "clock_source" );

    // Name hints (only when the model ships profiles)
    double simDesc = 0.0, simProfile = 0.0;

    if( m_model.hintsKind == "hashed_ngram_v1" )
    {
        std::string text = PP_HINTS::HintsToText( aQuery.hints );

        if( !text.empty() )
        {
            std::vector<double> emb = PP_HINTS::Embed( text, m_model.hintsDim );
            auto                d = m_model.hintDescriptions.find( aCandidate.label );
            auto                p = m_model.hintProfiles.find( aCandidate.label );

            if( d != m_model.hintDescriptions.end() )
                simDesc = PP_HINTS::Cosine( emb, d->second );

            if( p != m_model.hintProfiles.end() )
                simProfile = PP_HINTS::Cosine( emb, p->second );
        }
    }

    f["hint_sim_desc"] = simDesc;
    f["hint_sim_profile"] = simProfile;

    f["constraint_ok"] = flag( aCandidate.constraints.ok );

    // Cross-pin context: what the chip's other pins already carry (only for models that ship a vocabulary)
    if( !m_model.contextVocab.empty() )
    {
        const std::string candFr = labelFamilyRole( aCandidate.label );
        const std::string func = aQuery.pinFunctions.empty() ? std::string() : aQuery.pinFunctions.front();
        std::set<std::string> sameFuncPins, withLabel, allPins;
        int                   nExact = 0, nFr = 0;
        std::map<std::string, int> bag;

        for( const PP_CHIP_PART& p : aQuery.chipParts )
        {
            nExact += p.label == aCandidate.label;
            nFr += labelFamilyRole( p.label ) == candFr;
            ++bag[labelFamilyRole( p.label )];
            allPins.insert( p.pins.begin(), p.pins.end() );

            if( !func.empty() && std::find( p.funcs.begin(), p.funcs.end(), func ) != p.funcs.end() )
            {
                sameFuncPins.insert( p.pins.begin(), p.pins.end() );

                if( p.label == aCandidate.label )
                    withLabel.insert( p.pins.begin(), p.pins.end() );
            }
        }

        sameFuncPins.erase( aQuery.pinKey );
        withLabel.erase( aQuery.pinKey );
        const double nParts = static_cast<double>( aQuery.chipParts.size() );

        f["ctx_n_exact"] = nExact;
        f["ctx_n_family_role"] = nFr;
        f["ctx_same_func_pins_with_label"] = static_cast<double>( withLabel.size() );
        f["ctx_same_func_pins_any"] = static_cast<double>( sameFuncPins.size() );
        f["ctx_same_func_frac"] = sameFuncPins.empty() ? -1.0 : static_cast<double>( withLabel.size() ) / sameFuncPins.size();
        f["ctx_chip_parts"] = nParts;
        f["ctx_chip_pins_loaded"] = static_cast<double>( allPins.size() );
        f["ctx_label_share"] = nParts > 0 ? nExact / nParts : -1.0;

        for( const std::string& v : m_model.contextVocab )
        {
            auto it = bag.find( v );
            f["ctx_bag:" + v] = it == bag.end() ? 0.0 : it->second;
        }
    }

}


std::vector<float> PP_ENGINE::assembleVector( const FEATURE_MAP& f ) const
{
    std::vector<float> vec( m_model.featureNames.size(), 0.0f );

    for( size_t i = 0; i < m_model.featureNames.size(); ++i )
    {
        auto it = f.find( m_model.featureNames[i] );

        if( it != f.end() )
            vec[i] = static_cast<float>( it->second );
    }

    return vec;
}




std::vector<float> PP_ENGINE::BuildFeatureVector( const PP_CANDIDATE& aCandidate, const PP_QUERY& aQuery ) const
{
    FEATURE_MAP f;
    queryFeatures( aQuery, f );
    candidateFeatures( aCandidate, aQuery, f );
    return assembleVector( f );
}


std::vector<PP_CANDIDATE> PP_ENGINE::FilterAndDiversify( const std::vector<PP_CANDIDATE>& aCandidates,
                                                         const std::vector<std::string>& aPinFunctions ) const
{
    bool allowConnector = false;

    for( const std::string& fn : aPinFunctions )
        allowConnector |= m_model.connectorFriendlyFunctions.count( fn ) > 0;

    std::vector<PP_CANDIDATE> cleaned;

    for( const PP_CANDIDATE& c : aCandidates )
    {
        if( m_model.suppressLabels.count( c.label ) )
        {
            if( PP_TEXT::StartsWith( c.label, "connector:" ) && allowConnector )
            {
                // keep: connectors are genuinely expected on this pin
            }
            else
            {
                continue;
            }
        }

        cleaned.push_back( c );
    }

    const std::vector<PP_CANDIDATE>& pool = cleaned.empty() ? aCandidates : cleaned;

    std::vector<PP_CANDIDATE>                    diverse, overflow;
    std::map<std::pair<std::string, std::string>, int> counts;

    for( const PP_CANDIDATE& c : pool )
    {
        auto parts = PP_TEXT::Split( c.label, ':' );
        std::pair<std::string, std::string> fr = { parts[0], parts.size() > 1 ? parts[1] : std::string() };

        if( counts[fr] < m_model.maxPerFamilyRole )
        {
            diverse.push_back( c );
            ++counts[fr];
        }
        else
        {
            overflow.push_back( c );
        }
    }

    diverse.insert( diverse.end(), overflow.begin(), overflow.end() );
    return diverse;
}


void PP_ENGINE::Demote( std::vector<PP_CANDIDATE>& aCandidates, const PP_QUERY& aQuery )
{
    auto familyRole = []( const std::string& aLabel )
    {
        std::vector<std::string> parts = PP_TEXT::Split( aLabel, ':' );
        return parts.size() > 1 ? parts[0] + ":" + parts[1] : parts[0];
    };

    auto isPull = []( const std::string& aKind )
    {
        return aKind == "resistor:pullup" || aKind == "resistor:pulldown";
    };

    bool power = false;

    for( const std::string& func : aQuery.pinFunctions )
        power = power || func == "power_in" || func == "power_out" || func == "ground";

    std::string name = aQuery.pinKey;
    std::transform( name.begin(), name.end(), name.begin(), []( unsigned char c ) { return std::toupper( c ); } );

    for( const char* supply : { "VDD", "VCC", "VSS", "GND", "VBAT", "VIN", "VOUT", "3V3", "5V" } )
        power = power || name.find( supply ) != std::string::npos;

    std::set<std::string> present;

    if( !power )
    {
        for( const PP_ATTACHMENT& att : aQuery.netAttachments )
        {
            std::string kind = familyRole( att.label );

            if( isPull( kind ) )
                present.insert( kind );
        }
    }

    if( !present.empty() )
    {
        std::stable_partition( aCandidates.begin(), aCandidates.end(),
                               [&]( const PP_CANDIDATE& c ) { return !present.count( familyRole( c.label ) ); } );
    }

    std::stable_partition( aCandidates.begin(), aCandidates.end(),
                           []( const PP_CANDIDATE& c )
                           {
                               std::string family = PP_TEXT::Split( c.label, ':' )[0];
                               return !( family.empty() || family == "~" || family == "other" );
                           } );
}


PP_RESULT PP_ENGINE::Suggest( const PP_QUERY& aQuery ) const
{
    auto t0 = std::chrono::steady_clock::now();

    PP_RESULT result;
    result.chipRef = aQuery.chipRef;
    result.chipKey = aQuery.chipKey;
    result.pin = aQuery.pinKey;
    result.functions = aQuery.pinFunctions;
    result.pinWarnings = m_model.rules.PinWarnings( aQuery.chipKey, aQuery.pinKey );

    std::vector<PP_CANDIDATE> shortlist =
            m_model.stage1.Predict( aQuery.chipKey, aQuery.chipFamily, aQuery.pinKey, aQuery.pinFunctions );

    std::vector<PP_CANDIDATE> filtered = m_model.rules.FilterAndAnnotate( aQuery.chipKey, aQuery.pinKey, shortlist );

    // A context ranker was trained on complete designs: on a sheet that is still nearly empty, frequency order is
    // the better guide (docs/EVAL_PROTOCOL.md, Amendment 5).
    const bool contextReady = m_model.contextVocab.empty()
                              || static_cast<int>( aQuery.chipParts.size() ) >= m_model.contextMinParts;

    if( m_model.hasBooster && !filtered.empty() && contextReady )
    {
        result.contextRanked = !m_model.contextVocab.empty();
        FEATURE_MAP base;
        queryFeatures( aQuery, base );

        for( PP_CANDIDATE& c : filtered )
        {
            FEATURE_MAP f = base;
            candidateFeatures( c, aQuery, f );
            c.rerankScore = m_model.booster.Predict( assembleVector( f ) );
            c.hasRerank = true;
        }

        std::stable_sort( filtered.begin(), filtered.end(),
                          []( const PP_CANDIDATE& a, const PP_CANDIDATE& b ) { return a.rerankScore > b.rerankScore; } );

        for( size_t i = 0; i < filtered.size(); ++i )
            filtered[i].rank = static_cast<int>( i ) + 1;
    }

    filtered = FilterAndDiversify( filtered, aQuery.pinFunctions );
    Demote( filtered, aQuery );

    result.abstain = filtered.empty();

    for( size_t i = 0; i < filtered.size() && i < 3; ++i )
    {
        PP_SUGGESTION s;
        s.rank = static_cast<int>( i ) + 1;
        s.cand = filtered[i];

        auto parts = PP_TEXT::Split( s.cand.label, ':' );
        s.partOrFamily = parts[0];
        s.role = parts.size() > 1 ? parts[1] : std::string();
        s.valueBucket = parts.size() > 2 ? parts[2] : std::string();
        s.wiring = s.partOrFamily + " (" + s.role + ") -> " + aQuery.pinKey;

        s.reasons.push_back( { "stats", "seen in " + std::to_string( static_cast<long>( std::nearbyint( s.cand.pSeen * 100 ) ) )
                                              + "% of designs (n=" + std::to_string( s.cand.nSupport ) + ")" } );

        for( const std::string& note : s.cand.constraints.notes )
            s.reasons.push_back( { "rule", note } );

        result.top3.push_back( std::move( s ) );
    }

    result.flags = m_model.rules.DetectOmissions( aQuery.chipKey, aQuery.chipRef, aQuery.attachmentsByPin, &m_model.stage1 );

    result.latencyMs =
            std::chrono::duration<double, std::milli>( std::chrono::steady_clock::now() - t0 ).count();
    return result;
}
