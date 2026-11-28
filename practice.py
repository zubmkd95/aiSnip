import json

# funtion to read json file and update status field if a hostname matches
def update_status_in_json(file_path, hostname, new_status):
    try:
        # Read the existing data from the JSON file
        with open(file_path, 'r') as file:
            data = json.load(file)

      #data is a list of dictionaries, we need to iterate through it
        for entry in data:
            if entry.get('hostname') == hostname:
                entry['status'] = new_status
                #write the updated data back to the JSON file
                with open(file_path, 'w') as file:
                    json.dump(data, file, indent=2)
    except FileNotFoundError:
        print(f"The file '{file_path}' does not exist.")
    except json.JSONDecodeError:
        print(f"Error decoding JSON from the file '{file_path}'.")
    except Exception as e:
        print(f"An error occurred: {e}")

####
####

#checking valid ips in a list
import ipaddress

def is_valid_ip(ips):
    #make a dictionary with two lists
    #valid and invalid ips
    result = {
        "valid": [],
        "invalid": []
    }
    for ip in ips:
        clean_ip = ip.strip()  # Remove leading/trailing whitespace
        try:
            #check if the ip is valid
            ipaddress.ip_address(clean_ip)
            result["valid"].append(clean_ip)
        except ValueError:
            result["invalid"].append(clean_ip)
    return result




#read pages from an api and return the data in a list

def get_all_items(fetch_page):
    all_items = []
    page = 1
    count = 0

    while page is not None and count < 101:
        reply = fetch_page(page)
        all_items.extend(reply['items'])
        page = reply["next"]
        count += 1
    return all_items

#
###
###




import time

def call_with_retries(func, retries=3, delay=0.1):
    wait = delay
    count = retries
    while count > 0:
        try:
            return func()
        except ConnectionError as e:
            count = count - 1
            if count == 0:
                raise RuntimeError(f"Failed after {retries} attempts: {e}") from e
            time.sleep(wait)
            wait = wait * 2  # Exponential backoff