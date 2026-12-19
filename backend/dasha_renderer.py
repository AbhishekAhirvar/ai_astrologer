
from backend.schemas import CompleteDashaInfo, DashaPeriod
from datetime import datetime
import swisseph as swe

def jd_to_str(jd: float) -> str:
    try:
        y, m, d, h = swe.revjul(jd)
        return f"{y:04d}-{m:02d}-{d:02d}"
    except:
        return ""

def create_dasha_html(dasha_info: CompleteDashaInfo) -> str:
    """
    Generate rich HTML representation of Dasha Analysis.
    """
    if not dasha_info:
        return "<p>No Dasha Data Available</p>"
        
    state = dasha_info.current_state
    
    # 1. Current Period Hierarchy
    html = """
    <div class="dasha-panel">
        <h3>Current Time - Vimshottari Dasha Data</h3>
        <div class="dasha-scroll">
        <table>
            <thead><tr>
                <th>Level</th>
                <th>Lord</th>
                <th>End Date (Approx)</th>
                <th>Balance (Years)</th>
            </tr></thead>
    """
    
    levels = [
        ('Maha Dasha', state.maha_dasha),
        ('Antar Dasha', state.antar_dasha),
        ('Pratyantar', state.pratyantar_dasha),
        ('Sookshma', state.sookshma_dasha),
        ('Prana', state.prana_dasha)
    ]
    
    for label, p in levels:
        if p:
            end_date = jd_to_str(p.end_jd)
            bal = f"{p.duration_years:.3f}" if p.duration_years else "-"
            
            html += f"""
            <tr>
                <td>{label}</td>
                <td class="dasha-lord">{p.lord}</td>
                <td>{end_date}</td>
                <td>{bal}</td>
            </tr>
            """
            
    html += "</table></div>"
    
    # 2. 120 Year Timeline Summary
    html += """
        <h3>120-Year Cycle Overview</h3>
        <div class="dasha-scroll">
        <table>
            <thead><tr>
                <th>Maha Dasha</th>
                <th>Duration</th>
                <th>Start</th>
                <th>End</th>
            </tr></thead>
    """
    
    for p in dasha_info.timeline:
        s_date = jd_to_str(p.start_jd)
        e_date = jd_to_str(p.end_jd)
        html += f"""
            <tr>
                <td class="dasha-lord">{p.lord}</td>
                <td>{p.duration_years:.1f} Y</td>
                <td>{s_date}</td>
                <td>{e_date}</td>
            </tr>
        """
        
    html += """
        </table>
        </div>
    </div>
    """
    
    return html
